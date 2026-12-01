"""Automatic startup cache cleanup when cache exceeds 500 MB."""
import logging
from pathlib import Path

from core.persistence import file_mutex

DEFAULT_MAX_CACHE_BYTES = 500 * 1024 * 1024
DEFAULT_TARGET_CACHE_BYTES = 350 * 1024 * 1024
_PROTECTED_SUFFIXES = frozenset({'.lock', '.tmp', '.part', '.partial'})


def _is_protected_file(path: Path, cache_root: Path, thumb_root: Path) -> bool:
    if path.suffix.lower() in _PROTECTED_SUFFIXES:
        return True
    try:
        rel_cache = path.relative_to(cache_root)
        if rel_cache.parts and rel_cache.parts[0] == 'quotes':
            return True
    except ValueError:
        pass
    try:
        rel_thumb = path.relative_to(thumb_root)
        if rel_thumb.parts == ('video_cache.json',):
            return True
    except ValueError:
        pass
    return False


def _collect_cache_files(workspace_dir: Path) -> tuple[list[tuple[int, int, int, Path]], int]:
    """Return ([(sort_time_ns, mtime_ns, size, path), ...], total_bytes) for cleanable cache files."""
    cache_root = workspace_dir / '.cache'
    thumb_root = workspace_dir / 'assets' / 'thumbnails'
    entries: list[tuple[int, int, int, Path]] = []
    total_bytes = 0
    for root in (cache_root, thumb_root):
        if not root.is_dir():
            continue
        for item in root.rglob('*'):
            if not item.is_file() or _is_protected_file(item, cache_root, thumb_root):
                continue
            try:
                stat = item.stat()
            except OSError:
                continue
            size = max(0, int(stat.st_size))
            mtime_ns = int(getattr(stat, 'st_mtime_ns', int(stat.st_mtime * 1_000_000_000)))
            atime_ns = int(getattr(stat, 'st_atime_ns', mtime_ns))
            entries.append((max(mtime_ns, atime_ns), mtime_ns, size, item))
            total_bytes += size
    return entries, total_bytes


def _prune_empty_dirs(cache_root: Path) -> None:
    if not cache_root.is_dir():
        return
    quotes_dir = cache_root / 'quotes'
    dirs = sorted((p for p in cache_root.rglob('*') if p.is_dir()), key=lambda p: len(p.parts), reverse=True)
    for folder in dirs:
        if folder == quotes_dir or quotes_dir in folder.parents:
            continue
        try:
            if not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass


def cleanup_cache(
    workspace_dir: str | Path,
    max_bytes: int = DEFAULT_MAX_CACHE_BYTES,
    target_bytes: int = DEFAULT_TARGET_CACHE_BYTES,
) -> dict:
    """Delete oldest cache files if total cleanable cache exceeds max_bytes, down to target_bytes.

    Preserves .cache/quotes/, assets/thumbnails/video_cache.json, all lock/temp files,
    and all persistent state/history files (quote_download_history.json, footage_usage.json,
    session_state.json, export_queue.json, output_videos/, etc.).
    """
    workspace = Path(workspace_dir)
    max_bytes = max(0, int(max_bytes))
    target_bytes = max(0, min(int(target_bytes), max_bytes))

    try:
        with file_mutex(workspace / 'reel_export.lock', timeout=0):
            with file_mutex(workspace / '.cache' / 'cache_cleanup.lock', timeout=0):
                entries, total_before = _collect_cache_files(workspace)
                if total_before <= max_bytes:
                    return {
                        'skipped': False,
                        'total_before': total_before,
                        'total_after': total_before,
                        'deleted_count': 0,
                        'freed_bytes': 0,
                    }

                entries.sort(key=lambda item: (item[0], item[1], item[2]))
                remaining = total_before
                deleted_count = 0
                freed_bytes = 0
                for _, _, size, path in entries:
                    if remaining <= target_bytes:
                        break
                    try:
                        path.unlink()
                        remaining -= size
                        freed_bytes += size
                        deleted_count += 1
                    except OSError:
                        continue

                if deleted_count > 0:
                    _prune_empty_dirs(workspace / '.cache')

                return {
                    'skipped': False,
                    'total_before': total_before,
                    'total_after': remaining,
                    'deleted_count': deleted_count,
                    'freed_bytes': freed_bytes,
                }
    except (TimeoutError, OSError) as exc:
        logging.info('Startup cache cleanup skipped: %s', exc)
        return {
            'skipped': True,
            'reason': 'busy',
            'total_before': 0,
            'total_after': 0,
            'deleted_count': 0,
            'freed_bytes': 0,
        }
