"""The spec's error shape: {"error": {"code", "message", "details"?}}."""

from __future__ import annotations

from typing import Any

from django.http import JsonResponse

STATUS = {
    "invalid": 422,
    "unauthenticated": 401,
    "forbidden": 403,
    "not_found": 404,
    "conflict": 409,
    "too_large": 413,
    "rate_limited": 429,
    "error": 500,
}


class ChatError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None, status: int | None = None,
                 headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.status = status or STATUS.get(code, 400)
        self.headers = headers or {}

    def response(self) -> JsonResponse:
        body: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            body["details"] = self.details
        res = JsonResponse({"error": body}, status=self.status)
        for k, v in self.headers.items():
            res[k] = v
        return res


def not_found(what: str = "Conversation") -> ChatError:
    return ChatError("not_found", f"{what} not found.")


def forbidden(message: str = "You can't do that in this conversation.") -> ChatError:
    return ChatError("forbidden", message)


def invalid(field: str, message: str) -> ChatError:
    return ChatError("invalid", message, {field: [message]})
