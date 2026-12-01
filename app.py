# -*- coding: utf-8 -*-
"""Local desktop studio: threaded HTTP API, authoritative plans and queued render jobs."""
import sys
import os
import json
import logging
from pathlib import Path
import socket
import subprocess
import threading
import time
import webbrowser
import multiprocessing
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, unquote

# Must run before imports with optional multiprocessing hooks in frozen builds.
if __name__ == '__main__':
    multiprocessing.freeze_support()

BUNDLE_DIR = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
if getattr(sys, 'frozen', False):
    exe_dir = Path(sys.executable).parent
    BASE_DIR = next((p for p in [exe_dir, exe_dir.parent, exe_dir.parent.parent, Path.cwd()] if (p / 'CLIP TƯỢNG PHẬT LQ').is_dir()), exe_dir)
else:
    BASE_DIR = Path(__file__).resolve().parent
if '--workspace' in sys.argv:
    BASE_DIR=Path(sys.argv[sys.argv.index('--workspace')+1]).resolve()
    if not BASE_DIR.is_dir():raise ValueError('Thư mục dữ liệu không tồn tại.')

from core.quote_sync import QuoteSyncService
from core.video_detector import VideoDetector
from core.planner import build_plan, load_plan
from core.renderer import scene_overlay, overlay_key
from core.draft_media import DraftMediaService
from core.quote_downloads import QuoteDownloadHistory
from core.music_library import MusicLibraryService, music_tracks
from core.settings import normalize_settings, save_settings_patch, load_settings
from core.export_queue import ExportQueue, FootagePreferences
from core.jobs import JobManager
from core.downloads import SaveVideoService
from core.video_library import VideoLibraryService
from core.cache_cleanup import cleanup_cache

video_detector = None
jobs = None
downloads = None
video_library = None
quote_sync = None
draft_media = None
music_library = None
settings_lock = threading.Lock()


def read_settings():
    try:
        return load_settings(BASE_DIR)
    except (OSError, ValueError, TypeError):
        return normalize_settings()


class ReelRequestHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header('Cache-Control', 'no-cache')
        super().end_headers()

    def do_GET(self):
        try:
            path = unquote(urlparse(self.path).path)
            if path in ('/', '/index.html', '/app.js', '/draft_player.js', '/scroll_player.js', '/style.css'):
                name = 'index.html' if path == '/' else path[1:]
                return self._serve_file(BUNDLE_DIR / 'ui' / name, {'index.html': 'text/html; charset=utf-8', 'app.js': 'application/javascript; charset=utf-8', 'scroll_player.js':'application/javascript; charset=utf-8', 'draft_player.js':'application/javascript; charset=utf-8', 'style.css': 'text/css; charset=utf-8'}[name])
            if path == '/api/export_queue':return self._send_json(ExportQueue(BASE_DIR).snapshot())
            if path == '/api/footage_browser':return self._send_json(FootagePreferences(BASE_DIR).get())
            if path == '/api/health':
                return self._send_json(dict(success=True, version='multi-scene-v13', pid=os.getpid()))
            if path == '/api/quotes':
                return self._send_json(quote_sync.get_quotes())
            if path == '/api/quote_catalog':
                return self._send_json(QuoteDownloadHistory(BASE_DIR).annotate(quote_sync.snapshot()))
            if path == '/api/quote_sync':
                return self._send_json({**quote_sync.status(),'download_revision':QuoteDownloadHistory(BASE_DIR).snapshot()['revision']})
            if path == '/api/download_history':
                return self._send_json(QuoteDownloadHistory(BASE_DIR).snapshot())
            if path == '/api/music':
                return self._send_json(music_library.catalog(read_settings()))
            if path.startswith('/api/plan_music/'):
                plan=load_plan(path.rsplit('/',1)[-1],BASE_DIR)
                if not plan.get('music'):raise ValueError('Kế hoạch không có nhạc.')
                import mimetypes
                source=Path(plan['music']['path'])
                return self._serve_file(source,mimetypes.guess_type(source.name)[0] or 'application/octet-stream')
            if path.startswith('/api/music_file/'):
                track=next((t for t in music_tracks(BASE_DIR,read_settings()) if t['id']==path.rsplit('/',1)[-1]),None)
                if not track:raise ValueError('Bài nhạc không còn trong kho offline.')
                import mimetypes
                source=Path(track['path'])
                return self._serve_file(source,mimetypes.guess_type(source.name)[0] or 'application/octet-stream')
            if path == '/api/previous_draft':
                return self._send_json(QuoteDownloadHistory(BASE_DIR).previous_draft())
            if path == '/api/videos':
                videos=video_detector.scan_all_videos()
                saved=read_settings()
                for saved_path in [saved.get('video_path',''),*saved['imported_video_paths']]:
                    if saved_path and Path(saved_path).is_file() and all(v['path']!=saved_path for v in videos):
                        try:videos.append(video_detector.analyze_video(saved_path))
                        except (OSError,ValueError):pass
                if draft_media:draft_media.set_library(videos)
                return self._send_json(videos)
            if path.startswith('/api/draft_status/'):
                return self._send_json(draft_media.status(load_plan(path.rsplit('/',1)[-1], BASE_DIR)))
            if path.startswith('/api/draft_media/'):
                return self._serve_file(draft_media.media_path(path.rsplit('/',1)[-1]), 'video/mp4')
            if path == '/api/settings':
                return self._send_json(read_settings())
            if path.startswith('/api/jobs/'):
                return self._send_json(jobs.get(path.rsplit('/', 1)[-1]))
            if path.startswith('/api/scroll_asset/'):
                _, _, _, plan_id, part = path.split('/')
                plan = load_plan(plan_id,BASE_DIR)
                track = plan.get('text_track')
                if not track:raise ValueError('Kế hoạch không có chữ cuộn.')
                from core.scroll_text import tile_path, edge_mask
                if part == 'mask':
                    target = BASE_DIR/'.cache'/'scroll_text'/f'mask-{track["asset_key"]}.png'
                    target.parent.mkdir(parents=True,exist_ok=True)
                    if not target.is_file():
                        import uuid
                        tmp=target.with_name(uuid.uuid4().hex+'.png')
                        from PIL import Image
                        mask=edge_mask(track['rect']['width'],track['rect']['height'],track['edge_fade_top'],track['edge_fade_bottom'])
                        picture=Image.new('RGBA',mask.size,(255,255,255,255));picture.putalpha(mask);picture.save(tmp)
                        tmp.replace(target)
                else:
                    index = int(part)
                    if index < 0 or index >= len(track['tiles']):raise ValueError('Mảnh chữ không hợp lệ.')
                    target = tile_path(track,index,BASE_DIR)
                return self._serve_file(target,'image/png')
            if path.startswith('/api/overlay/'):
                _, _, _, plan_id, index = path.split('/')
                plan = load_plan(plan_id, BASE_DIR)
                scene = plan['scenes'][int(index)]
                folder = BASE_DIR / '.cache' / 'overlays'
                folder.mkdir(parents=True, exist_ok=True)
                suffix = f'-{scene["index"]}' if plan.get('text_track') else ''
                target = folder / (overlay_key(plan,scene)+suffix+'.png')
                if not target.is_file():
                    # Separate temporary files avoid races between parallel browser requests.
                    import uuid
                    tmp = folder / f'{uuid.uuid4().hex}.png'
                    scene_overlay(plan, scene, str(BASE_DIR)).save(tmp)
                    tmp.replace(target)
                return self._serve_file(target, 'image/png')
            routes = {'/api/thumb/': (BASE_DIR / 'assets' / 'thumbnails', 'image/jpeg'),
                      '/api/rendered_video/': (BASE_DIR / 'output_videos', 'video/mp4'),
                      '/api/preview_video/': (BASE_DIR / '.cache' / 'previews', 'video/mp4')}
            for prefix, (folder, mime) in routes.items():
                if path.startswith(prefix):
                    name = path[len(prefix):]
                    if name != Path(name).name or '\\' in name:
                        raise ValueError('Tên file không hợp lệ.')
                    return self._serve_file(folder / name, mime)
            self.send_error(404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as error:
            logging.exception('GET failed')
            self._send_json(dict(success=False, error=str(error)), 400)

    def do_POST(self):
        try:
            path = urlparse(self.path).path
            length = int(self.headers.get('Content-Length', 0))
            if length > 1024 * 1024:
                raise ValueError('Yêu cầu quá lớn.')
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
            if path == '/api/settings':
                settings = save_settings_patch(BASE_DIR, body)
                return self._send_json(dict(success=True, settings=settings))
            if path == '/api/quote_sync':
                return self._send_json(quote_sync.request_refresh(), 202)
            if path == '/api/startup_quote':
                return self._send_json(QuoteDownloadHistory(BASE_DIR).startup(quote_sync.snapshot(),read_settings()))
            if path == '/api/mark_quote_downloaded':
                history=QuoteDownloadHistory(BASE_DIR)
                history.mark(body.get('quote'),body.get('downloaded',True))
                return self._send_json({**history.annotate(quote_sync.snapshot()),'success':True})
            if path == '/api/download_music':
                return self._send_json(music_library.download(read_settings()),202)
            if path == '/api/open_music_folder':
                from core.music_library import music_folder
                folder=music_folder(BASE_DIR,read_settings());folder.mkdir(parents=True,exist_ok=True)
                os.startfile(str(folder));return self._send_json(dict(success=True))
            if path == '/api/export_queue':return self._send_json(ExportQueue(BASE_DIR).change(body))
            if path == '/api/footage_browser':return self._send_json(FootagePreferences(BASE_DIR).save(body))
            if path == '/api/plan':
                return self._send_json(build_plan(body, BASE_DIR, video_detector))
            if path == '/api/draft_prepare':
                plan=load_plan(str(body.get('plan_id','')),BASE_DIR)
                return self._send_json(draft_media.prepare(plan,body.get('selected_scene',0)),202)
            if path == '/api/select_video_directory':
                result=video_library.select(body.get('use_default') is True)
                if not result.get('cancelled') and draft_media:draft_media.set_library(result['videos'])
                return self._send_json(result)
            if path == '/api/select_save_video':
                return self._send_json(downloads.select(body.get('quote', '')))
            if path == '/api/save_video':
                return self._send_json(downloads.save(str(body.get('save_token', '')), str(body.get('render_job_id', '')), jobs), 202)
            if path in ('/api/preview', '/api/render'):
                plan = load_plan(str(body['plan_id']), BASE_DIR) if body.get('plan_id') else build_plan(body, BASE_DIR, video_detector)
                job = jobs.submit(plan, preview=path == '/api/preview',
                                  preview_client=str(body.get('preview_client_id',''))[:80] if path == '/api/preview' else None)
                if path == '/api/preview' or body.get('async'):
                    return self._send_json(job, 202)
                # Legacy scripts still receive a completed render result.
                while job['status'] not in ('done', 'error'):
                    time.sleep(.2)
                    job = jobs.get(job['job_id'])
                return self._send_json(job.get('result', dict(success=False, error=job.get('error'))))
            if path == '/api/batch_render':
                job = jobs.batch_queue(video_detector)
                if body.get('async'):
                    return self._send_json(job, 202)
                while job['status'] not in ('done', 'error'):
                    time.sleep(.2)
                    job = jobs.get(job['job_id'])
                return self._send_json(job.get('result', dict(success=False, error=job.get('error'))))
            if path == '/api/open_folder':
                folder = BASE_DIR / 'output_videos'
                folder.mkdir(exist_ok=True)
                os.startfile(str(folder))
                return self._send_json(dict(success=True, path=str(folder)))
            if path == '/api/select_video':
                # A native picker returns a real local path, shared by preview and export.
                import tkinter as tk
                from tkinter.filedialog import askopenfilename
                root = tk.Tk()
                root.withdraw()
                root.attributes('-topmost', True)
                try:
                    name = askopenfilename(parent=root, title='Chọn video nền', filetypes=[('Video', '*.mp4 *.MOV *.mov *.mkv *.m4v')])
                finally:
                    root.destroy()
                return self._send_json(dict(success=True, video=video_detector.analyze_video(name) if name else None))
            self.send_error(404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as error:
            logging.exception('POST failed')
            self._send_json(dict(success=False, error=str(error), code=getattr(error,'code',None)), 409 if getattr(error,'code',None)=='footage_conflict' else 400)

    def _send_json(self, data, status=200):
        content = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _serve_file(self, path, mime):
        if not path.is_file():
            return self.send_error(404, 'File not found')
        size = path.stat().st_size
        start, end, status = 0, size - 1, 200
        range_header = self.headers.get('Range')
        if range_header:
            import re
            match = re.fullmatch(r'bytes=(\d*)-(\d*)', range_header)
            if not match or not any(match.groups()):
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{size}')
                self.end_headers()
                return
            left, right = match.groups()
            start = int(left) if left else max(0, size - int(right))
            end = min(int(right), size - 1) if right and left else size - 1
            if start >= size or start > end:
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{size}')
                self.end_headers()
                return
            status = 206
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(end - start + 1))
        if status == 206:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.end_headers()
        with path.open('rb') as source:
            source.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = source.read(min(256 * 1024, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def log_message(self, format, *args):
        logging.debug(format, *args)


def find_free_port(start_port=8765):
    for port in range(start_port, start_port + 50):
        with socket.socket() as sock:
            try:
                sock.bind(('127.0.0.1', port))
                return port
            except OSError:
                continue
    raise RuntimeError('Không tìm được cổng để mở ứng dụng.')


def launch_app_window(url):
    for p in [r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe', r'C:\Program Files\Microsoft\Edge\Application\msedge.exe', r'C:\Program Files\Google\Chrome\Application\chrome.exe']:
        if Path(p).is_file():
            subprocess.Popen([p, f'--app={url}', '--window-size=1420,940'])
            return
    webbrowser.open(url)


def main():
    global video_detector, jobs, downloads, video_library, quote_sync, draft_media, music_library
    logs = BASE_DIR / 'logs'
    logs.mkdir(exist_ok=True)
    logging.basicConfig(filename=logs / 'app.log', encoding='utf-8', level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    # Windowed PyInstaller executables have no stdout/stderr handles.
    if sys.stdout is None:
        sys.stdout = open(logs / 'console.log', 'a', encoding='utf-8')
    if sys.stderr is None:
        sys.stderr = sys.stdout
    try:
        cache_stats = cleanup_cache(BASE_DIR)
        if cache_stats.get('deleted_count'):
            logging.info(
                'Startup cache cleanup removed %d files (%.1f MB -> %.1f MB)',
                cache_stats['deleted_count'],
                cache_stats['total_before'] / (1024 * 1024),
                cache_stats['total_after'] / (1024 * 1024),
            )
    except Exception as exc:
        logging.warning('Startup cache cleanup failed: %s', exc)
    video_detector = VideoDetector(BASE_DIR)
    jobs = JobManager(BASE_DIR)
    downloads = SaveVideoService(BASE_DIR)
    video_library = VideoLibraryService(BASE_DIR, video_detector)
    quote_sync = QuoteSyncService(BASE_DIR, enabled='--no-sheet-sync' not in sys.argv)
    draft_media = DraftMediaService(BASE_DIR, jobs.export_busy)
    music_library = MusicLibraryService(BASE_DIR)
    if '--batch' in sys.argv:
        quote_sync.refresh()
        videos = video_detector.scan_all_videos()
        if not videos:
            raise ValueError('Kho video trống.')
        settings = read_settings()
        quotes = quote_sync.get_quotes()
        if not quotes:
            raise ValueError('Sheet chưa có câu nói để xuất nhiều Reel.')
        items = [{**settings, 'quote': q['quote'], 'video_path': videos[i % len(videos)]['path']} for i, q in enumerate(quotes)]
        job = jobs.batch(items, video_detector)
        while job['status'] not in ('done', 'error'):
            time.sleep(.5)
            job = jobs.get(job['job_id'])
        print(json.dumps(job, ensure_ascii=False))
        jobs.close()
        draft_media.close()
        return
    port = int(sys.argv[sys.argv.index('--port') + 1]) if '--port' in sys.argv else find_free_port()
    server = ThreadingHTTPServer(('127.0.0.1', port), ReelRequestHandler)
    server.daemon_threads = True
    quote_sync.start()
    url = f'http://127.0.0.1:{port}'
    logging.info('Studio started: %s', url)
    print('Auto Reel: ' + url, flush=True)
    if '--headless' not in sys.argv:
        threading.Timer(.3, launch_app_window, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        quote_sync.close()
        draft_media.close()
        jobs.close()


if __name__ == '__main__':
    main()
