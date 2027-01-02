"""Exercise backup smoke orchestration without requiring Docker locally."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from scripts.check_compose_lab import verify_backup_restore


class BackupSmokeTests(unittest.TestCase):
    def run_smoke(self, *, dump=b"PGDMP", mismatch=False, restored_photo=b"image"):
        commands = []

        def compose(*args, **kwargs):
            commands.append(args)
            tool = args[3]
            if tool == "pg_dump":
                kwargs["stdout"].write(dump)
            elif tool == "pg_restore":
                self.assertEqual(kwargs["stdin"].read(), dump)
                self.assertIn("--dbname=inventory_restore", args)
                self.assertIn("--single-transaction", args)
            elif tool == "psql":
                database = args[args.index("-d") + 1]
                sql = args[-1]
                self.assertTrue(sql.startswith("SET ROLE inventory; "))
                if "encode(label," in sql:
                    return SimpleNamespace(stdout=restored_photo.hex().encode())
                if database == "inventory_restore" and mismatch:
                    return SimpleNamespace(stdout=b"different")
                return SimpleNamespace(stdout=b'{"asset_id":"TEST-001"}')
            return SimpleNamespace(stdout=b"")

        with tempfile.TemporaryDirectory() as work:
            verify_backup_restore(compose, Path(work), b"image")
        return commands

    def test_round_trip(self):
        commands = self.run_smoke()
        self.assertEqual([cmd[3] for cmd in commands[:3]],
                         ["pg_dump", "createdb", "pg_restore"])
        self.assertFalse(any("--clean" in cmd for cmd in commands))

    def test_empty_dump_fails(self):
        with self.assertRaisesRegex(RuntimeError, "Empty PostgreSQL backup"):
            self.run_smoke(dump=b"")

    def test_changed_rows_fail(self):
        with self.assertRaisesRegex(RuntimeError, "Restored assets differ"):
            self.run_smoke(mismatch=True)

    def test_wrong_photo_fails(self):
        with self.assertRaisesRegex(RuntimeError, "Restored label does not match"):
            self.run_smoke(restored_photo=b"tampered")


if __name__ == "__main__":
    unittest.main()
