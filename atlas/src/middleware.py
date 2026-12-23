from starlette.responses import JSONResponse
from fastapi import HTTPException
from python_multipart.multipart import parse_options_header


class BodyLimitMiddleware:
    def __init__(self, app) -> None:
        self.byte_limit = 33 * 1024 * 1024
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        # Check request type
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Check Content-Length
        headers = dict(scope["headers"])
        content_length = headers.get(b"content-length")
        if content_length is not None:
            if not content_length.isdigit():
                response = JSONResponse(status_code=400,
                                        content={"detail":"Invalid Content-Length"})
                await response(scope, receive, send)
                return
            digits = content_length.lstrip(b"0") or b"0"
            if len(digits) > len(str(self.byte_limit)) or int(digits) > self.byte_limit:
                response = JSONResponse(status_code=413,
                                        content={"detail":"Request body too large"})
                await response(scope, receive, send)
                return
        byte_count = 0
        # python-multipart 0.0.34 does not reject a truncated final part.
        # Fail inside the parser's receive loop so Starlette closes every spool.
        media, params = parse_options_header(headers.get(b"content-type", b""))
        boundary = params.get(b"boundary") if media == b"multipart/form-data" else None
        terminator = b"\r\n--" + boundary + b"--" if boundary else None
        tail = b""
        complete = False

        # Wrapper - Enforce the limit on the received HTTP body
        async def receive_wrapper():
            nonlocal byte_count, tail, complete
            message = await receive()

            if message["type"] == "http.request":
                byte_count += len(message.get("body", b""))
                if byte_count > self.byte_limit:
                    raise HTTPException(status_code=413, detail="Request body too large")
                if terminator and not complete:
                    body = message.get("body", b"")
                    complete = terminator in body or terminator in tail + body[:len(terminator)]
                    if not complete and not message.get("more_body", False):
                        raise HTTPException(status_code=400, detail="Incomplete multipart body")
                    tail = (tail + body[-len(terminator):])[-len(terminator):]
            return message

        await self.app(scope, receive_wrapper, send)
