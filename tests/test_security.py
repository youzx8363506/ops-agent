import unittest

from ops_agent.security import redact_text


class SecurityTests(unittest.TestCase):
    def test_redacts_secrets_before_analysis(self):
        result = redact_text("password=hello token:abc Authorization: Bearer xyz")
        self.assertNotIn("hello", result)
        self.assertNotIn("abc", result)
        self.assertNotIn("xyz", result)


if __name__ == "__main__":
    unittest.main()
