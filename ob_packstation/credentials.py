"""Salted slow hashes for operator PINs and badge codes.

A station checks a PIN or a badge offline against these hashes, so both sides must use the same
algorithm: PBKDF2-HMAC-SHA256 over the UTF-8 text, hex encoded. A PIN has its own random salt;
a badge hash uses one salt per site, so a scanned badge needs a single hash to be looked up and
badge codes can be kept unique.

The badge salt is derived from the site's encryption key, so every request that needs it before
it is stored computes the same value (two parallel first uses cannot store different salts). It
is then stored, so a later change of the encryption key does not invalidate the badges; a salt
already stored always wins.
"""

import hashlib
import hmac
import re
import secrets

import frappe
from frappe import _
from frappe.utils.password import get_encryption_key

ITERATIONS = 200_000
SALT_BYTES = 16
PIN_PATTERN = re.compile(r"[0-9]{4,6}", re.ASCII)
# At least 8 characters: a short (often printed, numeric) badge number is quick to guess.
BADGE_PATTERN = re.compile(r"[\x21-\x7e]{8,64}", re.ASCII)
BADGE_SALT_KEY = "ob_packstation_badge_salt"


def pbkdf2(secret: str, salt_hex: str, iterations: int = ITERATIONS) -> str:
	return hashlib.pbkdf2_hmac("sha256", secret.encode(), bytes.fromhex(salt_hex), iterations).hex()


def new_salt() -> str:
	return secrets.token_hex(SALT_BYTES)


def require_pin(pin) -> str:
	"""The PIN as text, or ValidationError unless it is 4 to 6 digits."""
	if not isinstance(pin, str) or not PIN_PATTERN.fullmatch(pin):
		frappe.throw(_("A PIN is 4 to 6 digits"), frappe.ValidationError)
	return pin


def require_badge(code) -> str:
	"""The badge code, or ValidationError unless it is 4 to 64 printable characters (no spaces)."""
	if not isinstance(code, str) or not BADGE_PATTERN.fullmatch(code):
		frappe.throw(_("A badge code is 8 to 64 printable characters without spaces"), frappe.ValidationError)
	return code


def badge_salt() -> str:
	"""The site's badge salt; changing it would invalidate every badge."""
	salt = frappe.db.get_global(BADGE_SALT_KEY)
	if not salt:
		salt = derived_badge_salt()
		frappe.db.set_global(BADGE_SALT_KEY, salt)
	return salt


def derived_badge_salt() -> str:
	"""The same 16 bytes for every request on this site (not the key itself: an HMAC of it)."""
	digest = hmac.new(get_encryption_key().encode(), b"ob_packstation badge salt v1", hashlib.sha256)
	return digest.hexdigest()[: SALT_BYTES * 2]


def badge_hash(code: str) -> str:
	return pbkdf2(code, badge_salt())
