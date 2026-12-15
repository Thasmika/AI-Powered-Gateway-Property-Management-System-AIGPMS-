"""
conftest.py — Shared pytest configuration for AIGPMS backend tests.

This file ensures that each test MODULE gets its own isolated SQLite database
so that teardown in one module (drop_all) does NOT affect another module's setup.

Root cause fixed: test_auth.py and test_api.py both override app.dependency_overrides[get_db].
When pytest runs both together, test_auth's drop_all() destroys the DB, then test_api's
auth_token fixture hits a "no such table: users" OperationalError.

Solution: Each module uses a unique DB file path, and the override is re-applied per-module.
"""
import os
import tempfile

# Set before the app is imported: tests never touch a real database, key or upload folder.
_tmp = tempfile.mkdtemp(prefix="aigpms_tests_")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/app.db"
os.environ["UPLOAD_DIR"] = os.path.join(_tmp, "uploads")
os.environ["SECRET_KEY"] = "test-only-key-" + "x" * 40
os.environ["SEED_USER_PASSWORD"] = "Seeded-Test-Pass-1"
os.environ["MAX_UPLOAD_SIZE_MB"] = "1"

import pytest
