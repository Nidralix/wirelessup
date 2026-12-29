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

    def test_clipboard_store_url_detection_dedup_and_limit(self):
        store = transfer.ClipboardStore(max_items=3)
        a = store.add("https://example.com/file", source="laptop")
        self.assertTrue(a["is_url"])
        b = store.add("kode otp 482910", source="phone")
        self.assertFalse(b["is_url"])
        # Adding same text as latest deduplicates instead of flooding
        b2 = store.add("kode otp 482910", source="phone")
        self.assertEqual(b2["id"], b["id"])
        self.assertEqual(len(store.list_items()), 2)

        store.add("baris 3", source="laptop")
        store.add("baris 4", source="laptop")
        items = store.list_items()
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["text"], "baris 4")
        self.assertTrue(store.remove(items[0]["id"]))
        store.clear()
        self.assertEqual(store.list_items(), [])

    def test_shelf_queue_and_pack_paths_to_zip(self):
        import zipfile

        f1 = self.external / "a.txt"
        f1.write_bytes(b"hello-a")
        sub = self.external / "folder_x"
        sub.mkdir()
        (sub / "b.txt").write_bytes(b"hello-b")

        shelf = transfer.ShelfQueue()
        added = shelf.add_paths([f1, sub])
        self.assertEqual(len(added), 2)
        self.assertTrue(any(it["is_dir"] for it in added))

        paths = shelf.pop_all_paths()
        self.assertEqual(len(paths), 2)
        self.assertEqual(shelf.list_items(), [])

        zip_path = transfer.pack_paths_to_zip(paths, self.root, name_hint="bundle")
        self.assertTrue(zip_path.is_file() and zip_path.suffix == ".zip")
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("a.txt", names)
            self.assertIn("folder_x/b.txt", names)
            self.assertEqual(zf.read("folder_x/b.txt"), b"hello-b")

    def test_config_defaults_enable_auto_push_and_auto_open(self):
        cfg_file = Path(self.tmp.name) / "fresh_cfg.json"
        cfg = transfer.load_config(cfg_file, self.root)
        self.assertTrue(cfg["auto_push_clipboard"])
        self.assertTrue(cfg["auto_open_received"])
        self.assertEqual(cfg["open_app_mode"], "explorer")
        self.assertEqual(cfg["open_app_path"], "")

        transfer.save_config(cfg_file, {
            "receive_dir": str(self.root),
            "share_dir": str(self.root),
            "last_pick_dir": str(self.root),
            "auto_push_clipboard": False,
            "auto_open_received": True,
            "open_app_mode": "custom",
            "open_app_path": r"C:\Program Files\WinRAR\WinRAR.exe",
        })
        reloaded = transfer.load_config(cfg_file, self.root)
        self.assertFalse(reloaded["auto_push_clipboard"])
        self.assertTrue(reloaded["auto_open_received"])
        self.assertEqual(reloaded["open_app_mode"], "custom")
        self.assertEqual(reloaded["open_app_path"], r"C:\Program Files\WinRAR\WinRAR.exe")

    def test_share_registry_attaches_batch_name_for_multi_file_push(self):
        f1 = self.external / "p1.jpg"
        f2 = self.external / "p2.jpg"
        f1.write_bytes(b"111")
        f2.write_bytes(b"222")
        reg = transfer.ShareRegistry()
        added = reg.add_paths([f1, f2], batch="Batch_0805")
        self.assertEqual(len(added), 2)
        self.assertEqual(added[0]["batch"], "Batch_0805")
        self.assertEqual(added[1]["batch"], "Batch_0805")

    def test_upload_sparse_part_file_and_accepts_memoryview_zero_copy(self):
        mgr = transfer.ChunkedUploadManager(self.root)
        try:
            init = mgr.init_upload("", "sparse_fast.bin", 200_000, 1700000009, chunk_size=100_000)
            uid = init["upload_id"]
            part_file = self.root / transfer.TMP_DIR_NAME / f"{uid}.part"
            self.assertTrue(part_file.is_file())

            buf1 = bytearray(b"B" * 100_000)
            buf0 = bytearray(b"A" * 100_000)
            # Out-of-order write using memoryview without bytes() copy
            mgr.write_chunk(uid, 1, 100_000, memoryview(buf1))
            mgr.write_chunk(uid, 0, 0, memoryview(buf0))
            done = mgr.complete_upload(uid)
            out = (self.root / done["saved"]).read_bytes()
            self.assertEqual(len(out), 200_000)
            self.assertEqual(out[:10], b"A" * 10)
            self.assertEqual(out[100_000:100_010], b"B" * 10)
        finally:
            mgr.close_all()

    def test_pack_paths_to_zip_uses_zip_stored_for_lan_speed(self):
        import zipfile
        big_txt = self.external / "notes.txt"
        big_txt.write_bytes(b"ABCD" * 5000)
        zp = transfer.pack_paths_to_zip([big_txt], self.root, name_hint="lanpack")
        with zipfile.ZipFile(zp, "r") as zf:
            info = zf.getinfo("notes.txt")
            self.assertEqual(info.compress_type, zipfile.ZIP_STORED)

    def test_async_writer_concurrent_out_of_order_chunks_exact_bytes(self):
        import concurrent.futures
        mgr = transfer.ChunkedUploadManager(self.root)
        try:
            chunk_sz = 64 * 1024
            count = 12
            total_sz = chunk_sz * count
            init = mgr.init_upload("", "async_test.bin", total_sz, 1700000011, chunk_size=chunk_sz)
            uid = init["upload_id"]
            order = list(reversed(range(count)))

            def send_one(idx: int) -> None:
                data = bytearray([idx % 251]) * chunk_sz
                mgr.write_chunk(uid, idx, idx * chunk_sz, memoryview(data))

            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                list(ex.map(send_one, order))

            done = mgr.complete_upload(uid)
            out = (self.root / done["saved"]).read_bytes()
            self.assertEqual(len(out), total_sz)
            for idx in range(count):
                seg = out[idx * chunk_sz : (idx + 1) * chunk_sz]
                self.assertEqual(seg, bytes([idx % 251]) * chunk_sz)
        finally:
            mgr.close_all()

    def test_init_upload_rejects_fat32_4gb_plus(self):
        from unittest import mock
        mgr = transfer.ChunkedUploadManager(self.root)
        try:
            with (
                mock.patch.object(transfer.sys, "platform", "win32"),
                mock.patch.object(transfer.win_native, "get_volume_filesystem", return_value="FAT32"),
            ):
                with self.assertRaises(ValueError) as ctx:
                    mgr.init_upload("", "huge.iso", 4 * 1024 * 1024 * 1024, 1, chunk_size=8 * 1024 * 1024)
            self.assertIn("FAT32", str(ctx.exception))
        finally:
            mgr.close_all()


if __name__ == "__main__":
    unittest.main()
