"""School migration tests; no live Firebase is used."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import migrate_school_ids


class SchoolMigrationTest(unittest.TestCase):
    def test_only_documents_without_school_id_are_listed(self):
        missing = SimpleNamespace(id="missing", to_dict=lambda: {"school_id": None})
        blank = SimpleNamespace(id="blank", to_dict=lambda: {"school_id": "  "})
        existing = SimpleNamespace(id="existing", to_dict=lambda: {"school_id": "school-a"})
        client = MagicMock()
        client.collection.return_value.stream.return_value = [missing, blank, existing]

        self.assertEqual(
            [
                ("teacher_permissions", "missing"),
                ("teacher_permissions", "blank"),
                ("practices", "missing"),
                ("practices", "blank"),
            ],
            migrate_school_ids.missing_documents(client),
        )

    def test_apply_rechecks_value_and_does_not_overwrite_existing_school(self):
        reference = MagicMock()
        client = MagicMock()
        client.collection.return_value.document.return_value = reference
        transaction = MagicMock()
        client.transaction.return_value = transaction
        reference.get.return_value = SimpleNamespace(
            exists=True, to_dict=lambda: {"school_id": "school-a"}
        )

        with patch.object(migrate_school_ids.firestore, "transactional", lambda function: function):
            changed = migrate_school_ids.apply_if_missing(
                client, "practices", "practice-1", "default"
            )

        self.assertFalse(changed)
        transaction.update.assert_not_called()


if __name__ == "__main__":
    unittest.main()
