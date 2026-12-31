"""Azure Functions entry (Python v2 model) for the access broker.

One catch-all HTTP route hands every request to ``ae_access_broker.web.Web``, which checks the box
key itself (the platform level is anonymous on purpose). A timer tidies the table. Nothing here
logs a request URL, header or body, a setting value or an exception message."""

from __future__ import annotations

import logging
import os
from urllib.parse import urlsplit

import azure.functions as func

from ae_access_broker import wiring

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)
log = logging.getLogger("broker")
_WEB = None


def web():
    global _WEB
    if _WEB is None:
        _WEB = wiring.build_web(os.environ)
    return _WEB


@app.route(route="{*path}", methods=[m for m in func.HttpMethod])
def broker_http(req: func.HttpRequest) -> func.HttpResponse:
    status, body = web().handle(
        req.method,
        urlsplit(req.url).path,
        dict(req.params),
        dict(req.headers),
        req.get_body(),
    )
    return func.HttpResponse(
        body=body,
        status_code=status,
        mimetype="application/json",
        headers={"Cache-Control": "no-store"},
    )


@app.timer_trigger(
    schedule="0 */5 * * * *", arg_name="timer", run_on_startup=False
)  # every 5 minutes
def broker_timer(timer: func.TimerRequest) -> None:  # noqa: ARG001
    broker = web().broker
    if broker is None:
        return
    try:
        broker.tidy()
    except Exception as e:  # noqa: BLE001 (log the class only; the next run tries again)
        log.warning("timer failed: %s", type(e).__name__)
