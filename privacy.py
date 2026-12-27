"""Pseudonymisation for the cold path (GDPR/CCPA-minded): raw user ids never reach long-term storage."""
import hashlib
import hmac


def pseudonymize(user_id, salt):
    """Stable keyed hash: the same user maps to the same token, so joins and CF still work.
    Keep the salt in a secret store (e.g. AWS Secrets Manager), never in the repo."""
    return "h_" + hmac.new(salt.encode(), user_id.encode(), hashlib.sha256).hexdigest()[:16]
