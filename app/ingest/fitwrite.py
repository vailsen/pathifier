"""Minimal FIT encoder: activities (synthetic test data) and courses (export to Garmin devices
and Garmin Connect). Decodable by fitdecode / the Garmin FIT SDK.
"""

import struct
from dataclasses import dataclass

FIT_EPOCH = 631065600  # 1989-12-31T00:00:00Z
SEMICIRCLES = 2**31 / 180

# base types
ENUM, UINT8, UINT16, SINT32, UINT32, UINT32Z = 0x00, 0x02, 0x84, 0x85, 0x86, 0x8C
STRING = 0x07  # fixed 16 bytes here (course names)
_FORMATS = {ENUM: "B", UINT8: "B", UINT16: "H", SINT32: "i", UINT32: "I", UINT32Z: "I",
            STRING: "16s"}  # fmt: skip
INVALID = {ENUM: 0xFF, UINT8: 0xFF, UINT16: 0xFFFF, SINT32: 0x7FFFFFFF, UINT32: 0xFFFFFFFF}

# sport / sub_sport values from the FIT profile
SPORT_RUNNING, SPORT_CYCLING, SPORT_WALKING, SPORT_HIKING = 1, 2, 11, 17
SUB_GENERIC, SUB_ROAD, SUB_MOUNTAIN, SUB_TRAIL = 0, 7, 8, 3


def _crc_table() -> list[int]:
    table = []
    for byte in range(256):
        crc = byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
        table.append(crc)
    return table


_CRC = _crc_table()


def crc16(data: bytes, crc: int = 0) -> int:
    """CRC-16/ARC as used by FIT."""
    table = _CRC
    for byte in data:
        crc = (crc >> 8) ^ table[(crc ^ byte) & 0xFF]
    return crc


def fit_time(unix_ts: float) -> int:
    return int(unix_ts) - FIT_EPOCH


def semicircles(deg: float) -> int:
    return round(deg * SEMICIRCLES)


@dataclass(frozen=True)
class _Message:
    local: int
    global_num: int
    fields: tuple[tuple[int, int], ...]  # (field_def_num, base_type)

    def definition(self) -> bytes:
        out = struct.pack("<BBBHB", 0x40 | self.local, 0, 0, self.global_num, len(self.fields))
        for num, base in self.fields:
            out += struct.pack("<BBB", num, struct.calcsize(_FORMATS[base]), base)
        return out

    def packer(self) -> struct.Struct:
        return struct.Struct("<B" + "".join(_FORMATS[b] for _, b in self.fields))


FILE_ID = _Message(0, 0, ((0, ENUM), (1, UINT16), (2, UINT16), (3, UINT32Z), (4, UINT32)))
EVENT = _Message(1, 21, ((253, UINT32), (0, ENUM), (1, ENUM)))
RECORD = _Message(
    2,
    20,
    (
        (253, UINT32),  # timestamp
        (0, SINT32),  # position_lat
        (1, SINT32),  # position_long
        (2, UINT16),  # altitude, scale 5 offset 500
        (3, UINT8),  # heart_rate
        (4, UINT8),  # cadence
        (5, UINT32),  # distance, scale 100
        (6, UINT16),  # speed, scale 1000
        (7, UINT16),  # power
    ),
)
_TOTALS = ((7, UINT32), (8, UINT32), (9, UINT32))  # elapsed, timer (scale 1000), distance
LAP = _Message(3, 19, ((253, UINT32), (2, UINT32), *_TOTALS, (25, ENUM)))
SESSION = _Message(
    4,
    18,
    (
        (253, UINT32),
        (2, UINT32),  # start_time
        (3, SINT32),  # start_position_lat
        (4, SINT32),  # start_position_long
        *_TOTALS,
        (11, UINT16),  # total_calories
        (14, UINT16),  # avg_speed
        (15, UINT16),  # max_speed
        (16, UINT8),  # avg_heart_rate
        (17, UINT8),  # max_heart_rate
        (22, UINT16),  # total_ascent
        (23, UINT16),  # total_descent
        (5, ENUM),  # sport
        (6, ENUM),  # sub_sport
        (25, UINT16),  # first_lap_index
        (26, UINT16),  # num_laps
    ),
)
ACTIVITY = _Message(
    5, 34, ((253, UINT32), (0, UINT32), (1, UINT16), (2, ENUM), (3, ENUM), (4, ENUM))
)


@dataclass(frozen=True)
class FitRecord:
    unix_ts: float
    lat: float
    lon: float
    ele: float
    distance_m: float
    speed_ms: float
    hr: int | None = None
    cadence: int | None = None
    power: int | None = None


@dataclass(frozen=True)
class FitSummary:
    sport: int
    sub_sport: int
    start_ts: float
    end_ts: float
    timer_s: float
    distance_m: float
    ascent_m: float
    descent_m: float
    calories: int
    avg_speed: float
    max_speed: float
    avg_hr: int | None
    max_hr: int | None


def _opt(value: int | None, base: int) -> int:
    return INVALID[base] if value is None else value


def _u16(value: float) -> int:
    return max(0, min(0xFFFE, round(value)))


def encode_activity(records: list[FitRecord], summary: FitSummary, serial: int) -> bytes:
    body = bytearray()

    def emit(msg: _Message, *values: int) -> None:
        body.extend(msg.packer().pack(msg.local, *values))

    for msg in (FILE_ID, EVENT, RECORD, LAP, SESSION, ACTIVITY):
        body.extend(msg.definition())

    start, end = fit_time(summary.start_ts), fit_time(summary.end_ts)
    emit(FILE_ID, 4, 1, 3121, serial, start)  # activity, garmin, product
    emit(EVENT, start, 0, 0)  # timer start

    record = RECORD.packer()
    for r in records:
        body.extend(
            record.pack(
                RECORD.local,
                fit_time(r.unix_ts),
                semicircles(r.lat),
                semicircles(r.lon),
                _u16((r.ele + 500) * 5),
                _opt(r.hr, UINT8),
                _opt(r.cadence, UINT8),
                round(r.distance_m * 100),
                _u16(r.speed_ms * 1000),
                _opt(r.power, UINT16),
            )
        )

    elapsed = round((summary.end_ts - summary.start_ts) * 1000)
    timer = round(summary.timer_s * 1000)
    distance = round(summary.distance_m * 100)
    emit(EVENT, end, 0, 4)  # timer stop_all
    emit(LAP, end, start, elapsed, timer, distance, summary.sport)
    first = records[0]
    emit(
        SESSION,
        end,
        start,
        semicircles(first.lat),
        semicircles(first.lon),
        elapsed,
        timer,
        distance,
        _u16(summary.calories),
        _u16(summary.avg_speed * 1000),
        _u16(summary.max_speed * 1000),
        _opt(summary.avg_hr, UINT8),
        _opt(summary.max_hr, UINT8),
        _u16(summary.ascent_m),
        _u16(summary.descent_m),
        summary.sport,
        summary.sub_sport,
        0,
        1,
    )
    emit(ACTIVITY, end, timer, 1, 0, 26, 1)  # manual, activity, stop

    header = struct.pack("<BBHI4s", 14, 0x20, 2132, len(body), b".FIT")
    header += struct.pack("<H", crc16(header))
    data = header + bytes(body)
    return data + struct.pack("<H", crc16(data))


# ------------------------------------------------------------------ courses

C_FILE_ID = _Message(0, 0, ((0, ENUM), (1, UINT16), (2, UINT16), (3, UINT32Z), (4, UINT32)))
C_COURSE = _Message(1, 31, ((5, STRING), (4, ENUM)))  # name, sport
C_LAP = _Message(
    2,
    19,
    (
        (253, UINT32), (2, UINT32),  # timestamp, start_time
        (3, SINT32), (4, SINT32), (5, SINT32), (6, SINT32),  # start/end lat/long
        *_TOTALS,
    ),
)  # fmt: skip
C_EVENT = _Message(3, 21, ((253, UINT32), (0, ENUM), (1, ENUM)))
C_RECORD = _Message(4, 20, ((253, UINT32), (0, SINT32), (1, SINT32), (2, UINT16), (5, UINT32)))


@dataclass(frozen=True)
class CoursePoint:
    unix_ts: float
    lat: float
    lon: float
    ele: float | None
    distance_m: float


def _course_name(name: str) -> bytes:
    raw = name.encode("utf-8")[:15]
    while raw:
        try:
            raw.decode("utf-8")  # do not cut a multi-byte character in half
            break
        except UnicodeDecodeError:
            raw = raw[:-1]
    return raw.ljust(16, b"\0")


def encode_course(points: list[CoursePoint], name: str, sport: int) -> bytes:
    """FIT course file (type 6): what Garmin devices expect for navigation."""
    if len(points) < 2:
        raise ValueError("A course needs at least two points.")
    body = bytearray()
    for msg in (C_FILE_ID, C_COURSE, C_LAP, C_EVENT, C_RECORD):
        body.extend(msg.definition())
    first, last = points[0], points[-1]
    start, end = fit_time(first.unix_ts), fit_time(last.unix_ts)
    body.extend(C_FILE_ID.packer().pack(C_FILE_ID.local, 6, 255, 0, 1, start))  # course, dev
    body.extend(C_COURSE.packer().pack(C_COURSE.local, _course_name(name), sport))
    elapsed = round((last.unix_ts - first.unix_ts) * 1000)
    body.extend(
        C_LAP.packer().pack(
            C_LAP.local, end, start, semicircles(first.lat), semicircles(first.lon),
            semicircles(last.lat), semicircles(last.lon), elapsed, elapsed,
            round(last.distance_m * 100),
        )
    )  # fmt: skip
    body.extend(C_EVENT.packer().pack(C_EVENT.local, start, 0, 0))  # timer start
    record = C_RECORD.packer()
    for p in points:
        altitude = INVALID[UINT16] if p.ele is None else _u16((p.ele + 500) * 5)
        body.extend(
            record.pack(C_RECORD.local, fit_time(p.unix_ts), semicircles(p.lat),
                        semicircles(p.lon), altitude, round(p.distance_m * 100))
        )  # fmt: skip
    body.extend(C_EVENT.packer().pack(C_EVENT.local, end, 0, 9))  # timer stop_disable_all
    header = struct.pack("<BBHI4s", 14, 0x20, 2132, len(body), b".FIT")
    header += struct.pack("<H", crc16(header))
    data = header + bytes(body)
    return data + struct.pack("<H", crc16(data))
