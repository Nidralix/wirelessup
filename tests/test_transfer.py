import concurrent.futures
import hashlib
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import transfer


class TestTransferCore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "From HP"
        self.root.mkdir()
        self.external = Path(self.tmp.name) / "External"
        self.external.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_safe_resolve_blocks_traversal(self):
        self.assertIsNone(transfer.safe_resolve(self.root, "../External"))
        self.assertIsNone(transfer.safe_resolve(self.root, "../../Windows"))
        self.assertEqual(transfer.safe_resolve(self.root, ""), self.root.resolve())

    def test_share_registry_zero_copy_and_remove(self):
        src = self.external / "movie.mkv"
        src.write_bytes(b"zero-copy-bytes")
        reg = transfer.ShareRegistry()
        added = reg.add_paths([src, self.external / "missing.bin", self.external])
        self.assertEqual(len(added), 1)
        token = added[0]["id"]
        self.assertEqual(added[0]["name"], "movie.mkv")
        self.assertEqual(added[0]["size"], 15)
        self.assertEqual(reg.get_path(token), src.resolve())
        # Verify nothing was copied into root
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertTrue(reg.remove(token))
        self.assertIsNone(reg.get_path(token))

    def test_event_hub_broadcasts_and_unsubscribes(self):
        hub = transfer.EventHub()
        q1 = hub.subscribe()
        q2 = hub.subscribe()
        hub.publish("inbox", {"count": 1})
        self.assertEqual(q1.get_nowait(), ("inbox", {"count": 1}))
        self.assertEqual(q2.get_nowait(), ("inbox", {"count": 1}))
        hub.unsubscribe(q2)
        hub.publish("inbox", {"count": 2})
        self.assertEqual(q1.get_nowait(), ("inbox", {"count": 2}))
        self.assertTrue(q2.empty())

    def test_parallel_chunked_upload_out_of_order_and_resume(self):
        mgr = transfer.ChunkedUploadManager(self.root)
        chunk_size = 64 * 1024  # 64 KB for fast unit test
        payload = bytes((i * 31) % 256 for i in range(chunk_size * 5 + 12345))
        expected_sha = hashlib.sha256(payload).hexdigest()

        init = mgr.init_upload("", "video.mp4", len(payload), 1700000000, chunk_size=chunk_size)
        uid = init["upload_id"]
        self.assertEqual(init["total_chunks"], 6)
        self.assertEqual(init["received"], [])

        # Upload first 2 chunks out of order
        mgr.write_chunk(uid, 4, 4 * chunk_size, payload[4 * chunk_size : 5 * chunk_size])
        mgr.write_chunk(uid, 0, 0, payload[0:chunk_size])

        # Simulate reconnect / resume: init returns already-received chunks
        resumed = mgr.init_upload("", "video.mp4", len(payload), 1700000000, chunk_size=chunk_size)
        self.assertEqual(resumed["upload_id"], uid)
        self.assertEqual(sorted(resumed["received"]), [0, 4])

        # Reject incomplete finalize
        with self.assertRaises(ValueError):
            mgr.complete_upload(uid)

        # Upload remaining 4 chunks concurrently from 4 threads
        missing = [1, 2, 3, 5]
        def send_one(idx: int):
            start = idx * chunk_size
            end = min(len(payload), start + chunk_size)
            return mgr.write_chunk(uid, idx, start, payload[start:end])

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(send_one, missing))
        self.assertTrue(all(r["ok"] for r in results))

        done = mgr.complete_upload(uid)
        dest = self.root / done["saved"]
        self.assertTrue(dest.is_file())
        self.assertEqual(hashlib.sha256(dest.read_bytes()).hexdigest(), expected_sha)

    def test_zero_byte_upload_and_collision_rename(self):
        mgr = transfer.ChunkedUploadManager(self.root)
        (self.root / "empty.txt").write_bytes(b"existing")
        init = mgr.init_upload("", "empty.txt", 0, 1700000001)
        self.assertEqual(init["total_chunks"], 0)
        done = mgr.complete_upload(init["upload_id"])
        self.assertEqual(done["saved"], "empty_1.txt")
        self.assertEqual((self.root / "empty_1.txt").read_bytes(), b"")

    def test_upload_rejects_bad_offset_and_traversal(self):
        mgr = transfer.ChunkedUploadManager(self.root)
        with self.assertRaises(ValueError):
            mgr.init_upload("../External", "hack.txt", 10, 1)
        init = mgr.init_upload("", "good.bin", 100, 1, chunk_size=50)
        with self.assertRaises(ValueError):
            mgr.write_chunk(init["upload_id"], 0, 10, b"x" * 50)  # wrong offset
        with self.assertRaises(ValueError):
            mgr.write_chunk(init["upload_id"], 0, 0, b"x" * 10)   # wrong length

    def test_is_dir_writable_true_for_dir_false_for_missing(self):
        self.assertTrue(transfer.is_dir_writable(self.root))
        self.assertFalse(transfer.is_dir_writable(self.root / "does_not_exist"))

    def test_portable_config_save_load_and_missing_path_fallback(self):
        cfg_file = Path(self.tmp.name) / "config.json"
        default_dir = self.root

        # Missing config -> falls back to default_dir
        cfg = transfer.load_config(cfg_file, default_dir)
        self.assertEqual(cfg["receive_dir"], str(default_dir.resolve()))
        self.assertEqual(cfg["share_dir"], str(default_dir.resolve()))

        # Save valid custom paths -> reloads exact paths
        transfer.save_config(cfg_file, {
            "receive_dir": str(self.root),
            "share_dir": str(self.external),
            "last_pick_dir": str(self.external),
        })
        reloaded = transfer.load_config(cfg_file, default_dir)
        self.assertEqual(reloaded["receive_dir"], str(self.root.resolve()))
        self.assertEqual(reloaded["share_dir"], str(self.external.resolve()))
        self.assertEqual(reloaded["last_pick_dir"], str(self.external.resolve()))

        # Simulate moving folder to another laptop where saved paths do not exist
        transfer.save_config(cfg_file, {
            "receive_dir": r"Z:\NonExistentLaptopDrive\Incoming",
            "share_dir": r"Z:\NonExistentLaptopDrive\Movies",
            "last_pick_dir": r"Z:\NonExistentLaptopDrive\Docs",
        })
        fallback = transfer.load_config(cfg_file, default_dir)
        self.assertEqual(fallback["receive_dir"], str(default_dir.resolve()))
        self.assertEqual(fallback["share_dir"], str(default_dir.resolve()))
        self.assertEqual(fallback["last_pick_dir"], str(default_dir.resolve()))


if __name__ == "__main__":
    unittest.main()
