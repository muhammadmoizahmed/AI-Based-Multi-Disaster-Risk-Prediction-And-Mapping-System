"""
Database Initialization Script for DisasterGuard
Creates database tables and an admin account from environment configuration.
"""

import os
import sys
from dotenv import load_dotenv

# Add project root to path for imports
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database.db_config import get_db_connection, initialize_database, USE_SQLITE
from utils.security import hash_password


def create_tables():
    """Create all required database tables (delegates to shared schema setup)."""
    return initialize_database()


def create_default_admin():
    """Create/refresh the admin account using ADMIN_EMAIL and ADMIN_PASSWORD.

    No password is hardcoded. If ADMIN_PASSWORD is not set, seeding is skipped
    so a production database never gets a predictable default credential.
    """
    env_path = os.path.join(os.path.dirname(__file__), '..', '.env')
    if os.path.exists(env_path):
        load_dotenv(env_path)

    admin_email = os.getenv('ADMIN_EMAIL', 'admin@disasterguard.com').strip()
    admin_password = os.getenv('ADMIN_PASSWORD', '').strip()
    if not admin_password:
        print("SKIP: Set ADMIN_PASSWORD in .env to create or refresh the admin account.")
        return True

    with get_db_connection() as conn:
        if not conn:
            return False
        try:
            cursor = conn.cursor()
            p = '?' if USE_SQLITE else '%s'
            cursor.execute(f"SELECT id FROM users WHERE email = {p}", (admin_email,))
            existing_admin = cursor.fetchone()
            hashed_pw = hash_password(admin_password)

            if existing_admin:
                cursor.execute(
                    f"UPDATE users SET password = {p}, role = 'admin', status = 'active' WHERE email = {p}",
                    (hashed_pw, admin_email),
                )
                print("INFO: Admin credentials refreshed from environment configuration")
            else:
                cursor.execute(
                    f"""INSERT INTO users (name, email, password, role, phone, location, status)
                        VALUES ({p}, {p}, {p}, 'admin', '', 'Headquarters', 'active')""",
                    ('System Admin', admin_email, hashed_pw),
                )
                print(f"SUCCESS: Admin account created for {admin_email}")
            conn.commit()
            return True
        except Exception as e:
            print(f"ERROR: Error creating admin: {e}")
            return False


def main():
    print("=" * 50)
    print("DisasterGuard Database Setup")
    print("=" * 50)

    # Step 1: Create tables
    print("\nStep 1: Creating database tables...")
    if not create_tables():
        return

    # Step 2: Create/refresh admin
    print("\nStep 2: Configuring admin account...")
    if not create_default_admin():
        return

    print("\n" + "=" * 50)
    print("SUCCESS: Database setup complete!")
    print("=" * 50)
    print("\nYou can now run the backend server:")
    print("   cd backend")
    print("   python main.py")


if __name__ == "__main__":
    main()
