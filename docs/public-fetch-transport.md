# Pinned public URL fetches and outbound proxies

`get_public_url` is the shared transport for ordinary webpage access and remote
document downloads, including `download_pdf_bytes`. For each outbound GET it
validates the destination addresses and connects to a validated numeric address.
It keeps the original HTTP authority and verifies TLS for the original HTTPS
hostname. Each redirect repeats these checks. `REQUESTS_CA_BUNDLE` and
`CURL_CA_BUNDLE` still select a trust store for certificate verification.

The transport checks which proxy Requests would select for each hop before it
resolves or sends that hop. Configured `HTTP_PROXY`, `HTTPS_PROXY`, and
`ALL_PROXY` values and explicit `NO_PROXY` exclusions follow Requests' URL
normalization and environment rules. If a proxy applies, the transport refuses
the hop: it neither connects directly nor sends the request to that proxy.
`download_pdf_bytes` stops on this refusal without retrying or trying another
candidate. The diagnostic does not include the proxy address or credentials.

Direct pinned fetching is available only where policy permits direct egress.
In a mandatory-proxy deployment those fetches are intentionally unavailable for
covered URLs. Operators must align the Requests-visible settings with their
egress policy and enforce it at the network boundary; the application cannot
infer proxy requirements that are not visible to Requests. `NO_PROXY` is for
policy-approved direct routes, not a way to make a mandatory-proxy fetch work.
This contract does not cover the optional authenticated-browser path, provider
clients, or DNS-only URL preflight.

Supporting mandatory-proxy fetching needs an architecture decision. Options
include a policy-approved proxy transport that demonstrably preserves validated
destination binding and original-authority TLS, or a separately trusted fetch
service that enforces the same destination, redirect and TLS policy at its own
boundary. Local validation followed by a proxy independently resolving the
target hostname is not an equivalent contract. Until the guarantees are
established and tested, keep the fetch unavailable for proxy-required routes.
