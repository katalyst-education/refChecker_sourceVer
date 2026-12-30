"""Consistent, user-facing failures for cited webpage access across check paths."""
import socket
import ssl

from requests import exceptions as request_errors
from urllib3 import exceptions as transport_errors


PAGE_NOT_REQUESTED = 'The cited page was not requested while its website limits requests (HTTP 429).'


class PinnedFetchProxyRequired(request_errors.RequestException):
    """A configured proxy is required for a hop the pinned transport cannot send."""

    description = ('Could not fetch the URL: this destination requires a network proxy, '
                   'which the address-pinned fetch does not support.')

    def __init__(self):
        super().__init__(self.description)


class ResponseTooLarge(request_errors.RequestException):
    """The response exceeds the size limit and was not read to its end."""

    description = 'Could not read the URL: the website returned a response that is too large to check.'

    def __init__(self):
        super().__init__(self.description)


class ReachedNonPublicAddress(request_errors.InvalidURL):
    """A valid address led the browser to one that is not public or no web page."""

    description = ('Could not read the web page: it led to an address that cannot be checked, '
                   'such as an internal sign-in page.')


def url_access_failure(details, status_code=None, failure_type=None):
    finding = {
        'error_type': 'unverified',
        'error_details': details,
        'verification_reason': 'url_access_failed',
    }
    if status_code is not None:
        finding['http_status'] = status_code
    if failure_type:
        finding['access_failure_type'] = failure_type
    return finding


def _exception_chain(error):
    """Read nested Requests/urllib3 causes without retaining per-request state."""
    pending, seen = [error], set()
    while pending:
        current = pending.pop()
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        pending.extend((current.__cause__, current.__context__,
                        getattr(current, 'reason', None), getattr(current, 'original_error', None)))
        pending.extend(current.args)


def request_access_failure(error):
    """Describe the observed failure while keeping transport details in logs."""
    chain = list(_exception_chain(error))

    def contains(*types):
        return any(isinstance(item, types) for item in chain)

    # Certificate errors may arrive inside urllib3's string-only SSL wrapper.
    certificate_failure = contains(ssl.SSLCertVerificationError) or any(
        'certificate verify failed' in str(item).lower()
        or 'certificate_verify_failed' in str(item).lower() for item in chain
    )
    if certificate_failure:
        kind = 'certificate_error'
        message = "Could not establish a secure connection: the website's certificate could not be verified."
    elif contains(request_errors.SSLError, transport_errors.SSLError, ssl.SSLError):
        kind = 'tls_error'
        message = 'Could not establish a secure connection: the encrypted connection failed.'
    elif contains(PinnedFetchProxyRequired):
        kind = 'proxy_error'
        message = PinnedFetchProxyRequired.description
    elif contains(request_errors.ProxyError, transport_errors.ProxyError):
        kind = 'proxy_error'
        message = 'Could not access the web page: the connection through the network proxy failed.'
    elif contains(request_errors.Timeout, transport_errors.ReadTimeoutError, TimeoutError) or any(
        type(item) is transport_errors.ConnectTimeoutError for item in chain
    ):
        kind = 'timeout'
        message = 'Could not fetch the web page: the website took too long to respond.'
    elif contains(socket.gaierror, transport_errors.NameResolutionError):
        kind = 'dns_error'
        message = "Could not find the website: its domain name could not be resolved (DNS)."
    elif contains(request_errors.TooManyRedirects):
        kind = 'redirect_error'
        message = 'Could not fetch the web page: the website redirected too many times.'
    elif contains(ReachedNonPublicAddress):
        kind = 'redirect_error'
        message = ReachedNonPublicAddress.description
    elif contains(request_errors.InvalidURL, request_errors.InvalidSchema, request_errors.MissingSchema):
        kind = 'invalid_url'
        message = 'Could not fetch the web page: the cited URL is invalid or uses an unsupported address format.'
    elif contains(request_errors.ConnectionError):
        kind = 'connection_error'
        message = 'Could not connect to the website: the server was unreachable or the connection was refused or interrupted.'
    elif contains(request_errors.ChunkedEncodingError, request_errors.ContentDecodingError):
        kind = 'response_error'
        message = 'Could not read the web page: the website returned an incomplete or unreadable response.'
    elif contains(ResponseTooLarge):
        kind = 'response_error'
        message = ResponseTooLarge.description
    elif isinstance(error, request_errors.HTTPError) and error.response is not None:
        return http_access_failure(error.response.status_code)
    else:
        kind = 'request_error'
        message = 'Could not fetch the web page: the request failed.'
    return url_access_failure(message, failure_type=kind)


def http_access_failure(status):
    if status == 401:
        kind, message = 'authentication_required', 'The website requires authentication'
    elif status == 403:
        kind, message = 'access_blocked', 'The website blocked access to the cited page'
    elif status == 404:
        kind, message = 'not_found', 'Web page not found'
    elif status == 410:
        kind, message = 'not_found', 'The web page has been removed'
    elif status == 429:
        kind, message = 'rate_limited', 'The website is limiting requests. Try again later'
    elif 500 <= status <= 599:
        kind, message = 'server_error', 'The website returned a server error. Try again later'
    else:
        kind, message = 'http_error', 'Could not fetch the web page: the website returned an unexpected response'
    return url_access_failure(f'{message} (HTTP {status}).', status, kind)
