"""Fill the secrets in .env with fresh random values."""
import base64, os, re, secrets

text = open(".env").read()


def put(key: str, value: str) -> None:
    global text
    text = re.sub(rf"^{key}=.*$", f"{key}={value}", text, flags=re.M)


put("POSTGRES_PASSWORD", secrets.token_urlsafe(24))
put("APP_DB_PASSWORD", secrets.token_urlsafe(24))
put("JWT_SECRET", secrets.token_urlsafe(48))
put("SECRETS_KEY", base64.urlsafe_b64encode(os.urandom(32)).decode())
open(".env", "w").write(text)
