# DNS Lookup Failed for Storefront URL

> Draft from synthetic incident INK-900013 (llm). An operator must review it before it joins `kb/`.

## Symptoms

- ERROR [publish] StorefrontError: storefront UK https://storefront-uk.inkwell.invalid gave up after 3 attempts: ConnectError: [Errno 11001] getaddrinfo failed
- dns_lookup(host=storefront-uk.inkwell.invalid): DNS lookup failed: [Errno 11001] getaddrinfo failed

## Root cause

The DNS lookup for the storefront URL failed with a getaddrinfo error.

## Fix

- Check the DNS record for the storefront URL and ensure it resolves correctly.

## Prevention

- Verify DNS records regularly to catch any issues before they affect the job.
- Implement DNS health checks as part of the job's pre-flight process.

## Evidence

    ERROR [publish] StorefrontError: storefront UK https://storefront-uk.inkwell.invalid gave up after 3 attempts: ConnectError: [Errno 11001] getaddrinfo failed
    dns_lookup(host=storefront-uk.inkwell.invalid): DNS lookup failed: [Errno 11001] getaddrinfo failed
