import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app as skribble
from services import player_stats


class PlayerDashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.stats_file_patch = mock.patch.object(
            player_stats, "STATS_FILE", Path(self.temp_dir.name) / "player_stats.json"
        )
        self.stats_file_patch.start()
        self.previous_testing = skribble.app.config["TESTING"]
        skribble.app.config["TESTING"] = True
        self.client = skribble.app.test_client()
        with self.client.session_transaction() as session:
            session["username"] = "Farah"
            session["player_id"] = "farah"
            session["auth_method"] = "bluetooth"
            session["admin"] = False

    def tearDown(self):
        skribble.app.config["TESTING"] = self.previous_testing
        self.stats_file_patch.stop()
        self.temp_dir.cleanup()

    def finish_game(self, game_id, farah_score, omar_score):
        with self.client.session_transaction() as session:
            session["game"] = {
                "id": game_id,
                "player1": "Farah",
                "player1_id": "farah",
                "player2": "Omar",
                "player2_id": "omar",
                "scores": {"Farah": farah_score, "Omar": omar_score},
                "rounds": 4,
                "round": 4,
                "difficulty": "casual",
                "finished": True,
            }
        return self.client.get("/game/over")

    def test_completed_games_are_saved_once_with_player_specific_results(self):
        self.finish_game("game-one", 30, 10)
        self.finish_game("game-two", 10, 30)
        self.finish_game("game-two", 10, 30)
        self.finish_game("game-three", 20, 20)

        response = self.client.get("/player/dashboard")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Games played</span><strong>3", response.data)
        self.assertIn(b"Wins</span><strong>1", response.data)
        self.assertIn(b"Losses</span><strong>1", response.data)
        self.assertIn(b"Draws</span><strong>1", response.data)
        self.assertEqual(response.data.count(b"Omar</td>"), 3)

        with self.client.session_transaction() as session:
            session["username"] = "Omar"
            session["player_id"] = "omar"
        response = self.client.get("/player/dashboard")
        self.assertIn(b"Games played</span><strong>3", response.data)
        self.assertIn(b"Wins</span><strong>1", response.data)
        self.assertIn(b"Losses</span><strong>1", response.data)

    def test_dashboard_requires_a_registered_signed_in_player(self):
        with self.client.session_transaction() as session:
            session.clear()
        response = self.client.get("/player/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.location)

    def test_admin_pages_load_the_shared_gesture_controller(self):
        with self.client.session_transaction() as session:
            session["username"] = "Mostafa"
            session["player_id"] = "mostafa"
            session["auth_method"] = "face"
            session["admin"] = True
        response = self.client.get("/admin")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"js/site_gestures.js", response.data)
        self.assertIn(b"id=\"gesture-pointer\"", response.data)


if __name__ == "__main__":
    unittest.main()
