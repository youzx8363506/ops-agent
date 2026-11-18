import copy
import json
import unittest
from pathlib import Path

from ops_agent.config import ConfigError, validate_config


ROOT = Path(__file__).resolve().parents[1]


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.example = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))

    def test_example_is_valid(self):
        validate_config(self.example)

    def test_duplicate_check_id_is_rejected(self):
        invalid = copy.deepcopy(self.example)
        invalid["checks"].append(copy.deepcopy(invalid["checks"][0]))
        with self.assertRaises(ConfigError):
            validate_config(invalid)


if __name__ == "__main__":
    unittest.main()
