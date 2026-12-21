"""One error shape for the API and MCP: a code, a reason, and a suggested next step."""


class ServiceError(Exception):
    def __init__(self, code: str, reason: str, next_step: str, status: int = 400, **details):
        super().__init__(f"{code}: {reason}")
        self.code = code
        self.reason = reason
        self.next_step = next_step
        self.status = status
        self.details = details

    def to_dict(self) -> dict:
        body = {"code": self.code, "reason": self.reason, "next_step": self.next_step}
        if self.details:
            body["details"] = self.details
        return body
