import os
import tempfile
import unittest
from pathlib import Path

from core.cache_cleanup import (
    DEFAULT_MAX_CACHE_BYTES,
    DEFAULT_TARGET_CACHE_BYTES,
    cleanup_cache,
)


def _write_sized(path: Path, size: int, mtime_sec: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'x' * size)
    os.utime(path, (mtime_sec, mtime_sec))
    return path


class TestCacheCleanup(unittest.TestCase):
    def test_defaults_are_500mb_and_350mb(self):
        self.assertEqual(DEFAULT_MAX_CACHE_BYTES, 500 * 1024 * 1024)
        self.assertEqual(DEFAULT_TARGET_CACHE_BYTES, 350 * 1024 * 1024)

    def test_noop_when_under_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            f1 = _write_sized(ws / '.cache' / 'draft_media' / 'a.mp4', 400, 1000.0)
            f2 = _write_sized(ws / 'assets' / 'thumbnails' / 't1.jpg', 300, 1001.0)
            stats = cleanup_cache(ws, max_bytes=1000, target_bytes=600)
            self.assertFalse(stats['skipped'])
            self.assertEqual(stats['deleted_count'], 0)
            self.assertEqual(stats['total_before'], 700)
            self.assertEqual(stats['total_after'], 700)
            self.assertTrue(f1.is_file())
            self.assertTrue(f2.is_file())

    def test_deletes_oldest_until_target_and_preserves_history_and_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            base_t = 1_700_000_000.0

            # Cleanable cache files (total = 1500 bytes, limit = 1000, target = 600)
            old_draft = _write_sized(ws / '.cache' / 'draft_media' / 'old.mp4', 400, base_t + 1)
            old_thumb = _write_sized(ws / 'assets' / 'thumbnails' / 'old_thumb.jpg', 300, base_t + 2)
            old_scroll = _write_sized(ws / '.cache' / 'scroll_text' / 'key1' / '0.png', 300, base_t + 3)
            new_preview = _write_sized(ws / '.cache' / 'previews' / 'new.mp4', 300, base_t + 4)
            new_overlay = _write_sized(ws / '.cache' / 'overlays' / 'ov.png', 200, base_t + 5)

            # Protected files (even with older mtimes)
            quotes_cache = _write_sized(ws / '.cache' / 'quotes' / 'google_sheet.json', 500, base_t - 100)
            video_cache_json = _write_sized(ws / 'assets' / 'thumbnails' / 'video_cache.json', 500, base_t - 100)
            temp_file = _write_sized(ws / '.cache' / 'draft_media' / 'in_progress.tmp', 500, base_t - 100)
            quote_history = _write_sized(ws / 'quote_download_history.json', 500, base_t - 100)
            footage_usage = _write_sized(ws / 'footage_usage.json', 500, base_t - 100)
            session_state = _write_sized(ws / 'session_state.json', 500, base_t - 100)
            export_queue = _write_sized(ws / 'export_queue.json', 500, base_t - 100)
            output_mp4 = _write_sized(ws / 'output_videos' / 'reel.mp4', 500, base_t - 100)

            stats = cleanup_cache(ws, max_bytes=1000, target_bytes=600)

            self.assertFalse(stats['skipped'])
            self.assertEqual(stats['total_before'], 1500)
            self.assertEqual(stats['deleted_count'], 3)
            self.assertEqual(stats['freed_bytes'], 1000)
            self.assertEqual(stats['total_after'], 500)

            # Oldest 3 cleanable files deleted
            self.assertFalse(old_draft.exists())
            self.assertFalse(old_thumb.exists())
            self.assertFalse(old_scroll.exists())
            # Empty subdir .cache/scroll_text/key1 should be pruned
            self.assertFalse((ws / '.cache' / 'scroll_text' / 'key1').exists())

            # Newer cleanable files kept (500 <= 600)
            self.assertTrue(new_preview.is_file())
            self.assertTrue(new_overlay.is_file())

            # All protected / persistent files untouched
            for protected in (
                quotes_cache,
                video_cache_json,
                temp_file,
                quote_history,
                footage_usage,
                session_state,
                export_queue,
                output_mp4,
            ):
                self.assertTrue(protected.is_file(), f'Protected file deleted: {protected}')

    def test_skips_when_export_lock_is_held(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            cached = _write_sized(ws / '.cache' / 'draft_media' / 'a.mp4', 1200, 1000.0)
            # Lock the file directly via msvcrt/fcntl to simulate another process holding reel_export.lock.
            with (ws / 'reel_export.lock').open('a+b') as handle:
                if handle.tell() == 0:
                    handle.write(b'0')
                    handle.flush()
                handle.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    stats = cleanup_cache(ws, max_bytes=500, target_bytes=300)
                finally:
                    handle.seek(0)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

            self.assertTrue(stats['skipped'])
            self.assertEqual(stats['reason'], 'busy')
            self.assertTrue(cached.is_file())


if __name__ == '__main__':
    unittest.main()
