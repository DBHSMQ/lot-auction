class BusinessError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        detail: str,
        fields: dict[str, str] | None = None,
        meta: dict | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.detail = detail
        self.fields = fields or {}
        self.meta = meta or {}
        super().__init__(detail)


def validation_error(fields: dict[str, str]) -> BusinessError:
    from app.texts import VALIDATION

    return BusinessError(422, "validation_error", VALIDATION, fields)
