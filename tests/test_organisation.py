from app.auth import users
from app.db import Database
from app.library import access
from app.library.access import Share
from app.library.styles import (
    Resolver,
    Style,
    drop_folder_refs,
    load_styles,
    load_visibility,
    relocate_folder_refs,
    set_hidden,
    set_style,
)

PW = "password-1234"


def test_style_cascade() -> None:
    styles = {
        1: {
            ("folder", "Touren"): Style(color="#111111", pattern="dash"),
            ("folder", "Touren/Alpen"): Style(color="#222222"),
            ("file", "7"): Style(pattern="dot"),
            ("item", "70"): Style(color="#333333", icon="Summit"),
        }
    }
    r = Resolver(styles, {})
    assert r.style(1, "Touren/Alpen/x.gpx", 7, 70) == Style("#333333", "dot", "Summit")
    assert r.style(1, "Touren/Alpen/x.gpx", 7, 71) == Style("#222222", "dot", None)
    assert r.style(1, "Touren/y.gpx", 8, 80) == Style("#111111", "dash", None)
    assert r.style(1, "z.gpx", 9, 90) == Style()
    assert r.style(2, "Touren/y.gpx", 8, 80) == Style()  # other owner


def test_visibility_most_specific_wins() -> None:
    vis = {
        (1, "folder", "Touren"): True,
        (1, "folder", "Touren/Sichtbar"): False,
        (1, "file", "7"): False,
        (1, "item", "71"): True,
    }
    r = Resolver({}, vis)
    assert r.hidden(1, "Touren/a.gpx", 5, 50)
    assert r.hidden(1, "Touren/Tief/a.gpx", 5, 50)
    assert not r.hidden(1, "Touren/Sichtbar/a.gpx", 6, 60)
    assert not r.hidden(1, "Touren/b.gpx", 7, 70)  # file re-shown inside hidden folder
    assert r.hidden(1, "Touren/b.gpx", 7, 71)
    assert not r.hidden(1, "Anderes/a.gpx", 5, 50)
    assert not r.hidden(2, "Touren/a.gpx", 5, 50)


def test_permissions() -> None:
    shares = [
        Share(2, "bob", "folder", "Touren", None, "r"),
        Share(2, "bob", "folder", "Touren/Gemeinsam", None, "rw"),
        Share(3, "eva", "folder", "", None, "r"),
        Share(2, "bob", "file", "Privat/a.gpx", 9, "rw"),
        Share(2, "bob", "file", "Touren/b.gpx", 10, "rw"),
    ]
    assert access.permission(shares, 1, 1, "x") == "owner"
    assert access.permission(shares, 1, 2, "Touren/a.gpx") == "r"
    assert access.permission(shares, 1, 2, "Touren/Gemeinsam/a.gpx") == "rw"
    assert access.permission(shares, 1, 2, "TourenX/a.gpx") is None  # prefix, not folder
    assert access.permission(shares, 1, 2, "Privat/z.gpx") is None
    assert access.permission(shares, 1, 3, "irgendwas/a.gpx") == "r"
    assert access.permission(shares, 1, 2, "Privat/a.gpx") == "rw"  # single file
    assert access.permission(shares, 1, 2, "Privat/c.gpx") is None
    assert access.permission(shares, 1, 2, "Touren/b.gpx") == "rw"  # file beats folder
    # file inside a shared folder is no separate root
    assert access.share_roots(shares) == [shares[0], shares[2], shares[3]]
    assert access.scope_token(shares) == access.scope_token(list(reversed(shares)))
    assert access.scope_token(shares) != access.scope_token(shares[:2])


def test_shares_from_groups(db: Database) -> None:
    anna = users.create_user(db, "anna", PW)
    bob = users.create_user(db, "bob", PW)
    with db.connect() as conn:
        gid = conn.execute("INSERT INTO groups (name) VALUES ('Familie') RETURNING id").fetchone()[
            0
        ]
        conn.execute("INSERT INTO group_members VALUES (?, ?)", (gid, anna.id))
        conn.execute(
            "INSERT INTO shares VALUES (?, 'folder', 'Touren', 'group', ?, 'r')", (bob.id, gid)
        )
        assert access.shares_for(conn, anna.id) == [
            Share(bob.id, "bob", "folder", "Touren", None, "r")
        ]
        assert access.shares_for(conn, bob.id) == []  # own folders are not "shared with me"
        assert access.permission_for(conn, anna.id, bob.id, "Touren/x.gpx") == "r"
        users.set_active(db, bob.id, False)
        assert access.shares_for(conn, anna.id) == []  # deactivated owners disappear


def test_relocate_and_drop_folder_refs(db: Database) -> None:
    anna = users.create_user(db, "anna", PW)
    with db.connect() as conn:
        gid = conn.execute("INSERT INTO groups (name) VALUES ('G') RETURNING id").fetchone()[0]
        set_style(conn, anna.id, "folder", "Touren", Style(color="#111111"))
        set_style(conn, anna.id, "folder", "Touren/Alpen", Style(pattern="dot"))
        set_style(conn, anna.id, "folder", "TourenAlt", Style(pattern="dash"))
        set_hidden(conn, anna.id, anna.id, "folder", "Touren/Alpen", True)
        conn.execute(
            "INSERT INTO shares VALUES (?, 'folder', 'Touren/Alpen', 'group', ?, 'rw')",
            (anna.id, gid),
        )
        relocate_folder_refs(conn, anna.id, "Touren", "Archiv/Touren")
        styles = load_styles(conn, {anna.id})[anna.id]
        assert set(styles) == {
            ("folder", "Archiv/Touren"),
            ("folder", "Archiv/Touren/Alpen"),
            ("folder", "TourenAlt"),
        }
        assert (anna.id, "folder", "Archiv/Touren/Alpen") in load_visibility(conn, anna.id)
        acl = conn.execute("SELECT target_ref FROM shares").fetchone()[0]
        assert acl == "Archiv/Touren/Alpen"
        drop_folder_refs(conn, anna.id, "Archiv/Touren")
        assert set(load_styles(conn, {anna.id})[anna.id]) == {("folder", "TourenAlt")}
        assert conn.execute("SELECT count(*) FROM shares").fetchone()[0] == 0
