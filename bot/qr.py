"""Small helper for generating QR images for subscription links."""
import io

import qrcode


def subscription_qr_file(url):
    value = str(url or "").strip()
    if not value.startswith(("https://", "http://")):
        raise ValueError("لینک اشتراک معتبر نیست.")
    image = qrcode.make(value, error_correction=qrcode.constants.ERROR_CORRECT_M)
    output = io.BytesIO()
    image.save(output, format="PNG")
    output.seek(0)
    output.name = "hermes-subscription-qr.png"
    return output
