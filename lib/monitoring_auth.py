"""Credential classification and regional clients that retain the SDK provider."""
from botocore.exceptions import ClientError, BotoCoreError

AUTH_CODES = frozenset({"ExpiredToken", "ExpiredTokenException", "InvalidClientTokenId",
                        "InvalidToken", "InvalidTokenException", "UnrecognizedClientException",
                        "TokenRefreshRequired", "InvalidIdentityToken"})
AUTH_ERRORS = frozenset({"NoCredentialsError", "PartialCredentialsError", "CredentialRetrievalError",
                         "UnauthorizedSSOTokenError", "SSOTokenLoadError", "TokenRetrievalError",
                         "LoginInvalidCachedTokenError", "LoginTokenLoadError", "NoAuthTokenError",
                         "RefreshNonRecoverableWhenCredentialsExpiredError"})


def authentication_error(error):
    """Never interpret a generic AccessDenied as an expired credential."""
    if isinstance(error, ClientError):
        return error.response.get("Error", {}).get("Code") in AUTH_CODES
    return isinstance(error, BotoCoreError) and type(error).__name__ in AUTH_ERRORS


def reason(error):
    """AWS exception messages can contain sensitive data; keep operation and code only."""
    if isinstance(error, ClientError):
        return error.operation_name + " " + error.response["Error"]["Code"]
    return type(error).__name__


class RegionalSession:
    """Make regional clients from the original session, not frozen credential strings."""
    def __init__(self, session, region):
        self.session, self.region_name = session, region

    def client(self, service, **kwargs):
        return self.session.client(service, region_name=self.region_name, **kwargs)
