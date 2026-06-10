"""
First-time Robinhood login script.
Run this once on your Linux server to authenticate and save the session token.
The workers container will reuse the token on every subsequent start.

Usage:
    python scripts/rh-login.py

Or inside the workers container:
    docker exec -it dashboard-workers python /app/scripts/rh-login.py
"""
import os
import sys
import getpass

# Load .env if present
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import robin_stocks.robinhood as rh

TOKEN_PATH = os.path.expanduser(os.getenv("ROBINHOOD_TOKEN_PATH", "~/.tokens/"))
os.makedirs(TOKEN_PATH, exist_ok=True)

print("=" * 50)
print("  Robinhood First-Time Login")
print("=" * 50)

username = os.getenv("ROBINHOOD_USERNAME") or input("Robinhood email: ").strip()
password = os.getenv("ROBINHOOD_PASSWORD") or getpass.getpass("Password: ")

# Check if TOTP secret is configured
mfa_secret = os.getenv("ROBINHOOD_MFA_SECRET", "").strip()
mfa_code = None

if mfa_secret:
    try:
        import pyotp
        mfa_code = pyotp.TOTP(mfa_secret).now()
        print(f"Using TOTP MFA (auto-generated code: {mfa_code})")
    except ImportError:
        print("pyotp not installed — will prompt for MFA code")

if not mfa_code:
    mfa_code = input("MFA code (leave blank if not using MFA): ").strip() or None

print("\nLogging in...")

try:
    login_data = rh.login(
        username=username,
        password=password,
        mfa_code=mfa_code,
        store_session=True,
        pickle_name="robinhood_token",
        pickle_path=TOKEN_PATH,
        expiresIn=86400,
    )
    print("\n✓ Login successful!")
    print(f"  Token saved to: {TOKEN_PATH}robinhood_token.pickle")
    print("\nThe workers container will now start without prompting for credentials.")
    print("\nOptional: to enable fully automatic MFA on future logins,")
    print("add your authenticator TOTP secret to .env:")
    print("  ROBINHOOD_MFA_SECRET=your_totp_secret_here")
    print("\nYou can find this secret in your authenticator app setup,")
    print("or by disabling/re-enabling 2FA on Robinhood and saving the QR secret.")

except Exception as e:
    print(f"\n✗ Login failed: {e}")
    sys.exit(1)
