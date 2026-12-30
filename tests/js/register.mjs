// node --import tests/js/register.mjs: the browser's "/static/…" imports -> files in app/static
import { registerHooks } from "node:module";

const APP = new URL("../../app", import.meta.url).href;
registerHooks({
  resolve: (specifier, context, next) =>
    next(specifier.startsWith("/static/") ? APP + specifier : specifier, context),
});
