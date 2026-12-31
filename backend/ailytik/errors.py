class AppError(Exception):
    """An expected failure. The UI translates `code`; `message` is the English fallback."""

    def __init__(self, status: int, code: str, message: str, **params):
        super().__init__(message)
        self.status, self.code, self.message, self.params = status, code, message, params

    def body(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, "params": self.params}}
