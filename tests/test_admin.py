import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app as skribble
from services import admin_store


class AdminRoutesTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.config_file_patch = mock.patch.object(
            admin_store, "CONFIG_FILE", Path(self.temp_dir.name) / "admin_config.json"
        )
        self.config_file_patch.start()
        self.previous_testing = skribble.app.config["TESTING"]
        skribble.app.config["TESTING"] = True
        self.client = skribble.app.test_client()
        with self.client.session_transaction() as session:
            session["username"] = "Mostafa"
            session["player_id"] = "mostafa"
            session["auth_method"] = "face"
            session["admin"] = True
            session["_csrf_token"] = "test-csrf-token"

    def tearDown(self):
        skribble.app.config["TESTING"] = self.previous_testing
        self.config_file_patch.stop()
        self.temp_dir.cleanup()

    def post_admin(self, url, data):
        return self.client.post(url, data={**data, "csrf_token": "test-csrf-token"})

    def test_admin_routes_require_face_authenticated_admin(self):
        with self.client.session_transaction() as session:
            session["auth_method"] = "bluetooth"
        self.assertEqual(self.client.get("/admin").status_code, 403)

        with self.client.session_transaction() as session:
            session["auth_method"] = "face"
            session["admin"] = True
        self.assertEqual(self.client.post("/admin/logout").status_code, 400)
        self.assertEqual(self.post_admin("/admin/logout", {}).status_code, 302)

    def test_face_login_grants_admin_only_for_verified_mostafa(self):
        with self.client.session_transaction() as session:
            session.clear()
            session["_csrf_token"] = "test-csrf-token"
        verified = {
            "available": True,
            "ready": True,
            "face": True,
            "identity": "Mostafa",
        }
        with mock.patch.object(skribble.face_service, "snapshot", return_value=verified):
            response = self.post_admin("/admin/login/face", {})
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertTrue(session["admin"])
            self.assertEqual(session["auth_method"], "face")
            self.assertEqual(session["player_id"], "mostafa")

    def test_face_login_rejects_a_different_identity(self):
        with self.client.session_transaction() as session:
            session.clear()
            session["_csrf_token"] = "test-csrf-token"
        state = {
            "available": True,
            "ready": True,
            "face": True,
            "identity": "Farah",
        }
        with mock.patch.object(skribble.face_service, "snapshot", return_value=state):
            response = self.post_admin("/admin/login/face", {})
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertNotIn("admin", session)

    def test_face_enrollment_requires_csrf_token(self):
        self.assertEqual(self.client.post("/api/face/enroll").status_code, 400)
        with mock.patch.object(skribble.face_service, "start_enroll", return_value=True):
            response = self.client.post(
                "/api/face/enroll", headers={"X-CSRF-Token": "test-csrf-token"}
            )
        self.assertEqual(response.status_code, 200)

    def test_admin_pages_render_in_separate_workspace(self):
        for path in ("/admin", "/admin/players", "/admin/words", "/admin/settings"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn(b"admin.css", response.data)

    def test_player_setup_still_uses_default_game_settings(self):
        with self.client.session_transaction() as session:
            session["username"] = "Farah"
            session["player_id"] = "farah"
            session["auth_method"] = "bluetooth"
            session["admin"] = False
        with mock.patch.object(skribble.scanner, "start"):
            response = self.client.get("/setup")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Casual", response.data)
        self.assertIn(b"Professional", response.data)

    def test_player_create_update_delete_updates_runtime_lookup(self):
        self.post_admin(
            "/admin/players",
            {"name": "Test Player", "bt_address": "AA:BB:CC:DD:EE:10", "tone": "gold"},
        )
        self.assertEqual(skribble.players.by_name("Test Player")["id"], "test-player")
        self.assertEqual(
            skribble.players.by_address("aa-bb-cc-dd-ee-10")["name"], "Test Player"
        )

        self.post_admin(
            "/admin/players/test-player/update",
            {"name": "Updated Player", "bt_address": "AA:BB:CC:DD:EE:11", "tone": "blue"},
        )
        self.assertIsNone(skribble.players.by_name("Test Player"))
        self.assertEqual(skribble.players.by_address("AA:BB:CC:DD:EE:11")["name"], "Updated Player")

        self.post_admin("/admin/players/test-player/delete", {})
        self.assertIsNone(skribble.players.by_name("Updated Player"))

    def test_word_create_update_delete_updates_runtime_bank(self):
        self.post_admin("/admin/words", {"difficulty": "casual", "word": "Moonbase"})
        self.assertIn("Moonbase", admin_store.get_words()["casual"])

        self.post_admin(
            "/admin/words/casual/update",
            {"old_word": "Moonbase", "word": "Space Station"},
        )
        self.assertIn("Space Station", admin_store.get_words()["casual"])

        self.post_admin(
            "/admin/words/casual/delete",
            {"word": "Space Station"},
        )
        self.assertNotIn("Space Station", admin_store.get_words()["casual"])

    def test_game_settings_create_update_delete_and_round_options(self):
        self.post_admin("/admin/settings", {"round_options": "2, 5, 8"})
        self.assertEqual(admin_store.get_game_settings()["round_options"], [2, 5, 8])

        self.post_admin(
            "/admin/settings/difficulties",
            {
                "key": "expert",
                "name": "Expert",
                "seconds": "75",
                "description": "More challenging prompts.",
                "words": "Word One, Word Two, Word Three, Word Four, Word Five, Word Six",
            },
        )
        self.assertIn("expert", admin_store.get_game_settings()["difficulties"])

        self.post_admin(
            "/admin/settings/difficulties/expert/update",
            {"name": "Expert Plus", "seconds": "90", "description": "Updated."},
        )
        self.assertEqual(
            admin_store.get_game_settings()["difficulties"]["expert"]["seconds"], 90
        )

        self.post_admin("/admin/settings/difficulties/expert/delete", {})
        self.assertNotIn("expert", admin_store.get_game_settings()["difficulties"])
        self.assertNotIn("expert", admin_store.get_words())


if __name__ == "__main__":
    unittest.main()
