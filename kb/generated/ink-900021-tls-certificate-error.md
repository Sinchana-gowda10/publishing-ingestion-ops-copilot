# Self-Signed SSL Certificate Error

> Draft from synthetic incident INK-900021 (llm). An operator must review it before it joins `kb/`.

## Symptoms

- Publish stage failed after 3 attempts
- Connection failed with error: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed

## Root cause

The publish stage failed due to a self-signed SSL certificate, causing the connection to fail.

## Fix

- Replace the self-signed certificate with a valid one issued by a trusted certificate authority

## Prevention

- Ensure all SSL certificates used in the system are valid and issued by a trusted certificate authority
- Regularly review and update SSL certificates to prevent self-signed certificates from being used

## Evidence

    ERROR [publish] StorefrontError: storefront IN https://127.0.0.1:64792 gave up after 3 attempts: ConnectError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed certificate (_ssl.c:1010)
    tcp_connect(host=127.0.0.1, port=64792): connected in 1 ms
