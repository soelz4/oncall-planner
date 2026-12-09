from rest_framework.exceptions import APIException
from rest_framework.response import Response


class APIError(APIException):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        super().__init__(detail)


def exception_handler(exc, context):
    from rest_framework.views import exception_handler as drf_exception_handler

    response = drf_exception_handler(exc, context)
    if response is None:
        return None
    if isinstance(exc, APIException) and "detail" in response.data:
        return response
    return Response({"detail": "اطلاعات ارسال‌شده معتبر نیست."}, status=response.status_code)
