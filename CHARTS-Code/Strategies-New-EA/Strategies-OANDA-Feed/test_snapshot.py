import os
import tempfile
import unittest

from hub import SnapshotReader


def write(path, text):
    with open(path, "w", encoding="ascii", newline="") as f:
        f.write(text)


HEADER = "unix_seconds_utc,bid,ask\r\n"


class SnapshotReaderTests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "gold_live.csv")

    def test_missing_file(self):
        self.assertEqual(SnapshotReader(self.path).read_new(), [])

    def test_first_read_returns_all_rows(self):
        write(self.path, HEADER + "100,1.0,1.1\r\n101,1.2,1.3\r\n")
        self.assertEqual(SnapshotReader(self.path).read_new(), [(100, 1.0, 1.1), (101, 1.2, 1.3)])

    def test_rewrite_returns_only_new_rows(self):
        r = SnapshotReader(self.path)
        write(self.path, HEADER + "100,1.0,1.1\r\n101,1.2,1.3\r\n")
        r.read_new()
        write(self.path, HEADER + "100,1.0,1.1\r\n101,1.2,1.3\r\n102,1.4,1.5\r\n")
        self.assertEqual(r.read_new(), [(102, 1.4, 1.5)])
        self.assertEqual(r.read_new(), [])

    def test_partial_last_line_waits(self):
        r = SnapshotReader(self.path)
        write(self.path, HEADER + "100,1.0,1.1\r\n101,1.2")
        self.assertEqual(r.read_new(), [(100, 1.0, 1.1)])
        write(self.path, HEADER + "100,1.0,1.1\r\n101,1.2,1.3\r\n")
        self.assertEqual(r.read_new(), [(101, 1.2, 1.3)])

    def test_bookmark_rolled_out_of_window(self):
        r = SnapshotReader(self.path)
        write(self.path, HEADER + "100,1,1\r\n101,1,1\r\n")
        r.read_new()
        # the old bookmark (101) is gone; keep rows newer than it by time
        write(self.path, HEADER + "300,2,2\r\n301,2,2\r\n")
        self.assertEqual(r.read_new(), [(300, 2.0, 2.0), (301, 2.0, 2.0)])

    def test_malformed_rows_skipped(self):
        write(self.path, HEADER + "junk\r\n100,abc,1\r\n101,1.0,1.1\r\n")
        self.assertEqual(SnapshotReader(self.path).read_new(), [(101, 1.0, 1.1)])


if __name__ == "__main__":
    unittest.main()
