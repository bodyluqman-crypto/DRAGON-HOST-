import os
import sqlite3
import zipfile
import subprocess
import signal
import shutil
import psutil
import time
import datetime
import json
import secrets
import re
import logging
import uuid
import mimetypes
from flask import Flask, render_template_string, request, redirect, url_for, session, jsonify, send_from_directory, send_file
from werkzeug.utils import secure_filename
from flask_socketio import SocketIO, emit
from werkzeug.security import generate_password_hash, check_password_hash
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_cors import CORS
from functools import wraps

# ===================================================================
# 🐉 DRAGON HOST - منصة الاستضافة المتكاملة
# ===================================================================

# إعداد السجلات
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.FileHandler('dragon.log'), logging.StreamHandler()]
)
logger = logging.getLogger('DRAGON')

app = Flask(__name__)
app.config['SECRET_KEY'] = 'DRAGON_HOST_ULTRA_SECURE_KEY_2026'
app.config['BASE_STORAGE'] = os.path.join(os.getcwd(), 'storage/instances')
app.config['UPLOAD_FOLDER'] = os.path.join(os.getcwd(), 'static/uploads')
app.config['GAME_FOLDER'] = os.path.join(os.getcwd(), 'storage/games')
app.config['MAX_CONTENT_LENGTH'] = 2048 * 1024 * 1024  # 2GB
app.config['BASE_URL'] = os.environ.get('BASE_URL', 'https://dragon-host.app')

# إنشاء المجلدات الإضافية
for folder in [app.config['GAME_FOLDER'], app.config['BASE_STORAGE'], app.config['UPLOAD_FOLDER']]:
    if not os.path.exists(folder):
        os.makedirs(folder)

# إعداد CORS
CORS(app, resources={r"/api/*": {"origins": "*"}})

# إعداد SocketIO
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')

# إعداد Limiter للحماية
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=["100 per minute", "1000 per hour"],
    storage_uri="memory://",
)

# متغيرات تتبع العمليات
running_procs = {}
start_times = {}

# قائمة أنواع الألعاب المدعومة
GAME_TYPES = {
    'minecraft': {'port': 25565, 'startup': 'server.jar', 'max_players': 100, 'icon': '⛏️'},
    'csgo': {'port': 27015, 'startup': 'srcds_run', 'max_players': 64, 'icon': '🔫'},
    'gmod': {'port': 27015, 'startup': 'srcds_run', 'max_players': 128, 'icon': '🎮'},
    'rust': {'port': 28015, 'startup': 'RustDedicated', 'max_players': 500, 'icon': '🦀'},
    'terraria': {'port': 7777, 'startup': 'TerrariaServer.exe', 'max_players': 255, 'icon': '🌍'},
    'factorio': {'port': 34197, 'startup': 'factorio', 'max_players': 100, 'icon': '🏭'},
    'samp': {'port': 7777, 'startup': 'samp-server', 'max_players': 500, 'icon': '🚗'},
    'mta': {'port': 22003, 'startup': 'MTA Server', 'max_players': 500, 'icon': '🚗'},
}

# ========== قاعدة البيانات ==========

def get_db():
    db_path = os.path.join(os.getcwd(), 'storage/dragon.db')
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    db = get_db()
    
    # جدول المستخدمين
    db.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        fname TEXT, lname TEXT, username TEXT UNIQUE, email TEXT UNIQUE,
        password TEXT, pfp TEXT DEFAULT 'default.png',
        role TEXT DEFAULT 'user',
        status TEXT DEFAULT 'active',
        server_limit INTEGER DEFAULT 1,
        storage_limit INTEGER DEFAULT 1024,
        api_key TEXT UNIQUE,
        email_verified INTEGER DEFAULT 0,
        trial_end DATE,
        is_premium INTEGER DEFAULT 0,
        premium_expire DATE,
        premium_username TEXT,
        premium_password TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')
    
    # جدول الخوادم
    db.execute('''CREATE TABLE IF NOT EXISTS servers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        name TEXT,
        folder TEXT UNIQUE,
        status TEXT,
        startup TEXT,
        pid INTEGER,
        server_status TEXT DEFAULT 'active',
        port INTEGER,
        game_type TEXT,
        game_data TEXT,
        expire_date DATE,
        api_endpoint TEXT,
        api_key TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')
    
    # جدول الألعاب
    db.execute('''CREATE TABLE IF NOT EXISTS games (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        server_id INTEGER,
        game_name TEXT,
        game_type TEXT,
        file_path TEXT,
        download_url TEXT,
        version TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(server_id) REFERENCES servers(id) ON DELETE CASCADE
    )''')
    
    # جدول التذاكر
    db.execute('''CREATE TABLE IF NOT EXISTS tickets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        subject TEXT,
        message TEXT,
        status TEXT DEFAULT 'open',
        admin_reply TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')
    
    # جدول الإعدادات
    db.execute('''CREATE TABLE IF NOT EXISTS admin_settings (
        id INTEGER PRIMARY KEY,
        username TEXT, password TEXT,
        popup_title TEXT, popup_msg TEXT, popup_img TEXT, show_popup INTEGER DEFAULT 0
    )''')
    
    # جدول النشاطات
    db.execute('''CREATE TABLE IF NOT EXISTS activity_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        action TEXT,
        ip TEXT,
        user_agent TEXT,
        details TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')
    
    # جدول IP المحظورة
    db.execute('''CREATE TABLE IF NOT EXISTS blocked_ips (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ip TEXT UNIQUE,
        reason TEXT,
        expires_at TIMESTAMP,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')
    
    # جدول جلسات الألعاب
    db.execute('''CREATE TABLE IF NOT EXISTS game_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        server_id INTEGER,
        player_name TEXT,
        player_ip TEXT,
        session_id TEXT,
        active INTEGER DEFAULT 1,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')
    
    # إنشاء مدير افتراضي
    admin = db.execute('SELECT * FROM admin_settings WHERE id=1').fetchone()
    if not admin:
        hashed = generate_password_hash('DRAGON2026')
        db.execute('INSERT INTO admin_settings (id, username, password) VALUES (1, "DRAGON ADMIN", ?)', (hashed,))
    
    # إنشاء مستخدم تجريبي (مدير دائم)
    test = db.execute('SELECT * FROM users WHERE username="dragon_admin"').fetchone()
    if not test:
        hashed = generate_password_hash('admin123')
        api_key = secrets.token_urlsafe(32)
        db.execute('''INSERT INTO users 
            (fname, lname, username, email, password, role, status, server_limit, api_key, email_verified, is_premium)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            ('Dragon', 'Admin', 'dragon_admin', 'admin@dragon.host', hashed, 'admin', 'active', 999, api_key, 1, 1))
    
    db.commit()
    db.close()
    logger.info("✅ تم تهيئة قاعدة البيانات بنجاح")

init_db()

# ========== دوال المساعدة ==========

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        db = get_db()
        user = db.execute('SELECT * FROM users WHERE id=?', (session['user_id'],)).fetchone()
        db.close()
        if not user or user['status'] != 'active':
            session.clear()
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        db = get_db()
        user = db.execute('SELECT * FROM users WHERE id=?', (session['user_id'],)).fetchone()
        db.close()
        if not user or user['role'] != 'admin':
            return "🚫 Access Denied", 403
        return f(*args, **kwargs)
    return decorated

def get_user():
    if 'user_id' not in session:
        return None
    db = get_db()
    user = db.execute('SELECT * FROM users WHERE id=?', (session['user_id'],)).fetchone()
    db.close()
    return user

def log_activity(user_id, action, details=None):
    try:
        db = get_db()
        db.execute('INSERT INTO activity_logs (user_id, action, ip, user_agent, details) VALUES (?, ?, ?, ?, ?)',
                   (user_id, action, request.remote_addr, request.headers.get('User-Agent', ''), details))
        db.commit()
        db.close()
    except Exception as e:
        logger.error(f"Error logging activity: {e}")

def is_ip_blocked(ip):
    db = get_db()
    blocked = db.execute('SELECT * FROM blocked_ips WHERE ip=? AND expires_at > datetime("now")', (ip,)).fetchone()
    db.close()
    return blocked is not None

def block_ip(ip, reason="Suspicious activity", hours=24):
    db = get_db()
    db.execute('INSERT OR REPLACE INTO blocked_ips (ip, reason, expires_at) VALUES (?, ?, datetime("now", "+? hours"))',
               (ip, reason, hours))
    db.commit()
    db.close()
    logger.warning(f"🚫 Blocked IP: {ip} - {reason}")

def get_precise_uptime(start_timestamp):
    if not start_timestamp:
        return "Offline"
    diff = int(time.time() - start_timestamp)
    months, rem = divmod(diff, 2592000)
    days, rem = divmod(rem, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    parts = []
    if months > 0: parts.append(f"{months}mo")
    if days > 0: parts.append(f"{days}d")
    if hours > 0: parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    return " ".join(parts)

def generate_api_key():
    return secrets.token_urlsafe(32)

def is_trial_valid(user):
    if user['is_premium']:
        return True
    if user['trial_end']:
        trial_end = datetime.datetime.strptime(user['trial_end'], '%Y-%m-%d')
        return datetime.datetime.now() < trial_end
    return False

def get_trial_end():
    return (datetime.datetime.now() + datetime.timedelta(days=7)).strftime('%Y-%m-%d')

def is_server_expired(server):
    if server['expire_date']:
        expire_date = datetime.datetime.strptime(server['expire_date'], '%Y-%m-%d')
        return datetime.datetime.now() > expire_date
    return False

def generate_api_endpoint(folder, name):
    clean_name = re.sub(r'[^a-zA-Z0-9]', '', name).lower()
    return f"/api/project/{folder}/{clean_name}"

# ===================================================================
# 🎮 دوال إدارة الألعاب
# ===================================================================

@app.route('/upload/game/<int:server_id>', methods=['POST'])
@login_required
def upload_game(server_id):
    """رفع ملفات اللعبة وإنشاء رابط تنزيل"""
    db = get_db()
    server = db.execute('SELECT * FROM servers WHERE id=? AND user_id=?', (server_id, session['user_id'])).fetchone()
    db.close()
    
    if not server:
        return jsonify({'status': 'error', 'msg': 'Server not found'}), 404
    
    if 'game_file' not in request.files:
        return jsonify({'status': 'error', 'msg': 'No file uploaded'}), 400
    
    file = request.files['game_file']
    if file.filename == '':
        return jsonify({'status': 'error', 'msg': 'No file selected'}), 400
    
    # حفظ ملف اللعبة
    game_folder = os.path.join(app.config['GAME_FOLDER'], str(server_id))
    if not os.path.exists(game_folder):
        os.makedirs(game_folder)
    
    filename = secure_filename(file.filename)
    file_path = os.path.join(game_folder, filename)
    file.save(file_path)
    
    # إنشاء رابط تنزيل
    download_url = f"/download/game/{server_id}/{filename}"
    
    # حفظ في قاعدة البيانات
    db = get_db()
    db.execute('''INSERT INTO games (server_id, game_name, game_type, file_path, download_url, version)
                  VALUES (?, ?, ?, ?, ?, ?)''',
               (server_id, filename, server['game_type'], file_path, download_url, '1.0'))
    db.commit()
    db.close()
    
    return jsonify({
        'status': 'success',
        'download_url': download_url,
        'message': 'Game uploaded successfully'
    })

@app.route('/download/game/<int:server_id>/<filename>')
@login_required
def download_game(server_id, filename):
    """تحميل ملفات اللعبة"""
    db = get_db()
    game = db.execute('SELECT * FROM games WHERE server_id=? AND game_name=?', (server_id, filename)).fetchone()
    db.close()
    
    if not game:
        return "Game not found", 404
    
    # التحقق من صلاحية المستخدم
    db = get_db()
    server = db.execute('SELECT user_id FROM servers WHERE id=?', (server_id,)).fetchone()
    db.close()
    
    if not server or (server['user_id'] != session['user_id'] and session.get('role') != 'admin'):
        return "Access Denied", 403
    
    file_path = game['file_path']
    if not os.path.exists(file_path):
        return "File not found", 404
    
    return send_file(file_path, as_attachment=True, download_name=filename)

# ===================================================================
# 🔌 نظام API التلقائي للمشاريع
# ===================================================================

@app.route('/api/project/<folder>/<endpoint>', methods=['GET', 'POST', 'PUT', 'DELETE'])
def project_api(folder, endpoint):
    """API تلقائي للمشاريع المرفوعة"""
    # التحقق من وجود المشروع
    db = get_db()
    server = db.execute('SELECT * FROM servers WHERE folder=?', (folder,)).fetchone()
    db.close()
    
    if not server:
        return jsonify({'status': 'error', 'msg': 'Project not found'}), 404
    
    # التحقق من انتهاء صلاحية السيرفر
    if is_server_expired(server):
        return jsonify({'status': 'error', 'msg': 'Server expired'}), 403
    
    # التحقق من وجود ملف API
    api_file = os.path.join(app.config['BASE_STORAGE'], folder, 'api.py')
    if os.path.exists(api_file):
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location(f"api_{folder}", api_file)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            
            if hasattr(module, 'handle_request'):
                return module.handle_request(request, endpoint)
            elif hasattr(module, endpoint):
                return getattr(module, endpoint)()
            else:
                return jsonify({'status': 'error', 'msg': 'Endpoint not found'}), 404
        except Exception as e:
            logger.error(f"API error: {e}")
            return jsonify({'status': 'error', 'msg': str(e)}), 500
    
    # API تلقائي للمجلدات
    return auto_api_response(folder, endpoint)

def auto_api_response(folder, endpoint):
    """إنشاء استجابة API تلقائية"""
    path = os.path.join(app.config['BASE_STORAGE'], folder)
    
    files = []
    for root, dirs, filenames in os.walk(path):
        for f in filenames:
            if f != 'console.log':
                rel_path = os.path.relpath(os.path.join(root, f), path)
                files.append({
                    'name': f,
                    'path': rel_path,
                    'size': os.path.getsize(os.path.join(root, f))
                })
    
    return jsonify({
        'status': 'success',
        'project': {
            'name': folder,
            'endpoint': endpoint,
            'files_count': len(files),
            'files': files[:20]
        }
    })

# ===================================================================
# 👑 مسارات الإدارة (للمدفوعات والمستخدمين)
# ===================================================================

@app.route('/admin/premium/user', methods=['POST'])
@admin_required
def admin_set_premium():
    """تحديد مستخدم مدفوع (يوزر وباس)"""
    data = request.json
    user_id = data.get('user_id')
    premium_username = data.get('premium_username')
    premium_password = data.get('premium_password')
    premium_expire = data.get('premium_expire')
    
    db = get_db()
    hashed_pwd = generate_password_hash(premium_password) if premium_password else None
    
    db.execute('''UPDATE users SET 
        is_premium=1, 
        premium_username=?, 
        premium_password=?,
        premium_expire=?
        WHERE id=?''',
        (premium_username, hashed_pwd, premium_expire, user_id))
    db.commit()
    db.close()
    
    log_activity(session['user_id'], 'set_premium', f'User {user_id} set as premium')
    return jsonify({'status': 'success'})

@app.route('/admin/server/expire/<int:server_id>', methods=['POST'])
@admin_required
def admin_set_server_expire(server_id):
    """تحديد تاريخ انتهاء السيرفر"""
    data = request.json
    expire_date = data.get('expire_date')
    
    db = get_db()
    db.execute('UPDATE servers SET expire_date=? WHERE id=?', (expire_date, server_id))
    db.commit()
    db.close()
    
    log_activity(session['user_id'], 'set_server_expire', f'Server {server_id} expire date: {expire_date}')
    return jsonify({'status': 'success'})

@app.route('/admin/game/download/<int:server_id>')
@admin_required
def admin_get_game_download(server_id):
    """الحصول على رابط تحميل اللعبة"""
    db = get_db()
    games = db.execute('SELECT * FROM games WHERE server_id=?', (server_id,)).fetchall()
    db.close()
    
    games_list = [dict(g) for g in games]
    return jsonify({'status': 'success', 'games': games_list})

# ===================================================================
# 📄 صفحات HTML (مدمجة)
# ===================================================================

HOME_PAGE = '''
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1, user-scalable=0">
    <title>🐉 DRAGON HOST | Deploy Anything</title>
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.1/css/all.min.css">
    <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;600;700;800&display=swap">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/animate.css/4.1.1/animate.min.css"/>
    <script src="https://unpkg.com/scrollreveal"></script>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; font-family: 'Plus Jakarta Sans', sans-serif; scroll-behavior: smooth; }
        :root { --bg: #09090f; --accent: #7c3aed; --accent2: #00d4ff; --accent-glow: rgba(124,58,237,0.55); --glass: rgba(255,255,255,0.05); --border: rgba(255,255,255,0.12); --text-main: #ffffff; --text-sec: #a1a1a6; }
        body { background: radial-gradient(circle at top, #3b076420, transparent 45%), radial-gradient(circle at bottom, #0891b220, transparent 40%), #09090f; color: var(--text-main); overflow-x: hidden; }
        #matrix { position: fixed; top: 0; left: 0; width: 100%; height: 100%; z-index: -1; opacity: 0.15; }
        nav { display: flex; justify-content: space-between; align-items: center; padding: 15px 8%; background: rgba(9,9,15,0.8); backdrop-filter: blur(20px); position: sticky; top: 0; z-index: 100; border-bottom: 0.5px solid var(--border); }
        .logo { font-size: 22px; font-weight: 800; letter-spacing: -1px; display: flex; align-items: center; gap: 10px; }
        .logo i { color: var(--accent); filter: drop-shadow(0 0 8px var(--accent-glow)); }
        .btn-login { background: var(--accent); color: white; padding: 8px 18px; border-radius: 10px; text-decoration: none; font-weight: 700; font-size: 13px; transition: 0.3s; box-shadow: 0 4px 15px var(--accent-glow); display: flex; align-items: center; gap: 6px; }
        .btn-login:hover { transform: translateY(-2px); box-shadow: 0 6px 20px var(--accent-glow); }
        .hero { text-align: center; padding: 120px 5% 60px; min-height: 85vh; display: flex; flex-direction: column; justify-content: center; align-items: center; }
        .hero h1 { font-size: clamp(35px, 8vw, 60px); margin-bottom: 20px; font-weight: 800; line-height: 1.1; text-shadow: 0 0 25px #7c3aed, 0 0 50px #00d4ff; }
        .hero span { color: var(--accent); text-shadow: 0 0 20px var(--accent-glow); }
        .hero p { color: var(--text-sec); font-size: 18px; max-width: 650px; margin: 0 auto 40px; }
        .main-btns { display: flex; gap: 15px; justify-content: center; flex-wrap: wrap; }
        .btn-main { padding: 15px 35px; border-radius: 15px; text-decoration: none; font-weight: 700; display: inline-flex; align-items: center; gap: 10px; transition: 0.4s; border: 1px solid var(--border); position: relative; overflow: hidden; }
        .btn-primary { background: linear-gradient(135deg, #7c3aed, #00d4ff); color: white; border: none; box-shadow: 0 10px 25px var(--accent-glow); }
        .btn-secondary { background: var(--glass); color: white; backdrop-filter: blur(10px); }
        .btn-main:hover { transform: translateY(-5px); }
        .features { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 25px; padding: 60px 8%; }
        .card { background: var(--glass); border: 1px solid var(--border); padding: 35px; border-radius: 28px; transition: 0.5s; text-align: left; backdrop-filter: blur(25px); box-shadow: 0 0 35px rgba(124,58,237,0.18); }
        .card:hover { border-color: var(--accent); transform: translateY(-10px) scale(1.02); box-shadow: 0 0 50px rgba(124,58,237,0.45); }
        .card i { font-size: 35px; color: var(--accent); margin-bottom: 20px; transition: 0.3s; }
        .card:hover i { transform: rotateY(360deg); }
        .contact { text-align: center; padding: 60px 8%; background: linear-gradient(180deg, transparent, var(--glass)); margin: 20px 8%; border-radius: 35px; border: 1px solid var(--border); }
        footer { text-align: center; padding: 40px; color: var(--text-sec); font-size: 13px; border-top: 1px solid var(--border); }
        .reveal { visibility: hidden; }
        @media (max-width: 768px) { .hero h1 { font-size: 40px; } .btn-main { width: 100%; justify-content: center; } }
    </style>
</head>
<body>
    <canvas id="matrix"></canvas>
    <nav>
        <div class="logo animate__animated animate__fadeInLeft"><i class="fas fa-dragon"></i> DRAGON<span>HOST</span></div>
        <div><a href="/login" class="btn-login">Login <i class="fas fa-sign-in-alt"></i></a></div>
    </nav>
    <div class="hero">
        <h1 class="reveal">Deploy <span>Anything</span> To The Cloud</h1>
        <p class="reveal">Deploy Python, Node.js, PHP, Java, websites and Telegram bots in seconds with DRAGON HOST.</p>
        <div class="main-btns reveal">
            <a href="/login" class="btn-main btn-primary"><i class="fas fa-rocket"></i> Deploy Now</a>
            <a href="https://t.me/DRAGONX1M" class="btn-main btn-secondary" target="_blank"><i class="fab fa-telegram"></i> Community</a>
        </div>
    </div>
    <div class="features">
        <div class="card reveal"><i class="fas fa-cloud-upload-alt"></i><h3>☁️ One Click Deploy</h3><p>Deploy your apps instantly with a single click. Zero configuration needed.</p></div>
        <div class="card reveal"><i class="fas fa-globe"></i><h3>🌐 Instant URL</h3><p>Get a unique, production-ready URL for every deployment immediately.</p></div>
        <div class="card reveal"><i class="fas fa-folder-open"></i><h3>📁 File Manager</h3><p>Manage your project files directly from the browser with ease.</p></div>
        <div class="card reveal"><i class="fas fa-terminal"></i><h3>🖥 Live Console</h3><p>Access a real-time terminal to monitor logs and run commands.</p></div>
        <div class="card reveal"><i class="fas fa-database"></i><h3>🗄 Database</h3><p>Integrated managed databases for PostgreSQL, MySQL, and Redis.</p></div>
        <div class="card reveal"><i class="fas fa-shield-alt"></i><h3>🛡 Security</h3><p>Built-in SSL, DDoS protection, and automatic security patches.</p></div>
    </div>
    <section class="contact reveal">
        <h2>Platform Statistics</h2>
        <div class="features" style="padding:20px 0 0 0;margin:0;">
            <div class="card" style="text-align:center;"><h1>99.9%</h1><p>Uptime</p></div>
            <div class="card" style="text-align:center;"><h1>24/7</h1><p>Support</p></div>
            <div class="card" style="text-align:center;"><h1>∞</h1><p>Deployments</p></div>
        </div>
    </section>
    <footer>&copy; 2026 DRAGON HOST | POWERED BY NE-CORE ADVANCED SYSTEMS</footer>
    <script>
        const canvas = document.getElementById('matrix');
        const ctx = canvas.getContext('2d');
        canvas.width = window.innerWidth;
        canvas.height = window.innerHeight;
        const letters = "DRAGONHOSTPYTHONNODEJSPHPJAVAAPI";
        const fontSize = 16;
        const columns = canvas.width / fontSize;
        const drops = Array(Math.floor(columns)).fill(1);
        function drawMatrix() {
            ctx.fillStyle = 'rgba(0,0,0,0.05)';
            ctx.fillRect(0, 0, canvas.width, canvas.height);
            ctx.fillStyle = '#7c3aed';
            ctx.font = fontSize + 'px monospace';
            for (let i = 0; i < drops.length; i++) {
                const text = letters.charAt(Math.floor(Math.random() * letters.length));
                ctx.fillText(text, i * fontSize, drops[i] * fontSize);
                if (drops[i] * fontSize > canvas.height && Math.random() > 0.975) drops[i] = 0;
                drops[i]++;
            }
        }
        setInterval(drawMatrix, 50);
        ScrollReveal().reveal('.reveal', { distance: '60px', duration: 1200, easing: 'cubic-bezier(0.5,0,0,1)', interval: 200, origin: 'bottom', reset: false });
    </script>
</body>
</html>
'''

LOGIN_PAGE = '''
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1, user-scalable=0">
    <title>🐉 DRAGON HOST | Login</title>
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.1/css/all.min.css">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/animate.css/4.1.1/animate.min.css"/>
    <script src="https://cdn.jsdelivr.net/npm/sweetalert2@11"></script>
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap');
        * { margin: 0; padding: 0; box-sizing: border-box; font-family: 'Plus Jakarta Sans', sans-serif; }
        :root { --accent: #7c3aed; --accent-glow: rgba(124,58,237,0.4); --bg: #000000; --card-bg: rgba(28,28,30,0.6); --border: rgba(255,255,255,0.12); --input-bg: rgba(255,255,255,0.06); --text-secondary: #8e8e93; }
        body { background: var(--bg); height: 100dvh; display: flex; justify-content: center; align-items: center; overflow: hidden; color: #fff; margin: 0; position: relative; }
        .mesh-bg { position: fixed; top: 0; left: 0; width: 100%; height: 100%; z-index: -1; overflow: hidden; }
        .orb { position: absolute; border-radius: 50%; filter: blur(100px); opacity: 0.5; animation: move 20s infinite alternate; }
        .orb-1 { width: 500px; height: 500px; background: #7c3aed; top: -10%; left: -10%; }
        .orb-2 { width: 400px; height: 400px; background: #00d4ff; bottom: -5%; right: -5%; animation-delay: -5s; }
        .orb-3 { width: 300px; height: 300px; background: #5856d6; top: 40%; left: 30%; animation-duration: 25s; }
        @keyframes move { from { transform: translate(0,0) scale(1); } to { transform: translate(100px,50px) scale(1.2); } }
        .login-card { width: 92%; max-width: 420px; background: var(--card-bg); backdrop-filter: blur(30px) saturate(200%); border: 1px solid var(--border); border-radius: 32px; padding: 40px 30px; text-align: center; box-shadow: 0 40px 80px rgba(0,0,0,0.5); z-index: 10; }
        .brand-icon { width: 80px; height: 80px; background: linear-gradient(145deg, #1c1c1e, #2c2c2e); border-radius: 22px; margin: 0 auto 20px; display: flex; align-items: center; justify-content: center; font-size: 35px; color: var(--accent); border: 1px solid var(--border); box-shadow: 0 10px 25px rgba(0,0,0,0.3); position: relative; }
        .brand-icon::after { content: ''; position: absolute; width: 100%; height: 100%; border-radius: 22px; border: 2px solid var(--accent); animation: pulse 3s infinite; }
        @keyframes pulse { 0% { transform: scale(1); opacity: 0.5; } 100% { transform: scale(1.4); opacity: 0; } }
        h2 { font-size: 30px; font-weight: 800; letter-spacing: -1.2px; margin: 0 0 8px; }
        .subtitle { color: var(--text-secondary); font-size: 15px; margin-bottom: 35px; font-weight: 500; }
        .input-wrapper { position: relative; margin-bottom: 20px; }
        .input-wrapper i.main-icon { position: absolute; left: 18px; top: 50%; transform: translateY(-50%); color: #636366; transition: 0.3s; font-size: 18px; }
        .input-wrapper input { width: 100%; padding: 18px 50px 18px 52px; background: var(--input-bg); border: 1px solid transparent; border-radius: 18px; color: #fff; font-size: 16px; outline: none; transition: all 0.3s ease; font-weight: 500; }
        .input-wrapper input:focus { background: rgba(255,255,255,0.01); border-color: var(--accent); box-shadow: 0 0 0 4px var(--accent-glow); }
        .input-wrapper input:focus ~ i.main-icon { color: var(--accent); }
        .pass-toggle { position: absolute; right: 18px; top: 50%; transform: translateY(-50%); color: #636366; cursor: pointer; padding: 5px; transition: 0.2s; }
        .pass-toggle:hover { color: #fff; }
        .btn-submit { width: 100%; padding: 18px; background: var(--accent); border: none; border-radius: 18px; color: #fff; font-size: 17px; font-weight: 700; cursor: pointer; transition: all 0.3s; display: flex; align-items: center; justify-content: center; gap: 10px; margin-top: 10px; box-shadow: 0 10px 20px rgba(124,58,237,0.3); }
        .btn-submit:hover { transform: translateY(-2px); filter: brightness(1.15); box-shadow: 0 15px 30px rgba(124,58,237,0.4); }
        .footer-link { margin-top: 25px; font-size: 14px; color: var(--text-secondary); }
        .footer-link a { color: var(--accent); text-decoration: none; font-weight: 700; }
        .swal2-ios-custom { background: rgba(30,30,32,0.9) !important; backdrop-filter: blur(25px) !important; border-radius: 24px !important; border: 1px solid var(--border) !important; color: white !important; }
    </style>
</head>
<body>
    <div class="mesh-bg"><div class="orb orb-1"></div><div class="orb orb-2"></div><div class="orb orb-3"></div></div>
    <div class="login-card animate__animated animate__zoomIn">
        <div class="brand-icon"><i class="fa-solid fa-dragon"></i></div>
        <h2>DRAGON HOST</h2>
        <p class="subtitle">Cloud Management & Security</p>
        <form id="authForm" onsubmit="handleAuth(event)">
            <div class="input-wrapper">
                <input type="email" name="email" placeholder="Email Address" required autocomplete="email">
                <i class="fa-solid fa-envelope-open main-icon"></i>
            </div>
            <div class="input-wrapper">
                <input type="password" name="password" id="passInput" placeholder="Password" required>
                <i class="fa-solid fa-key main-icon"></i>
                <i class="fa-solid fa-eye-slash pass-toggle" onclick="togglePassword()"></i>
            </div>
            <button type="submit" class="btn-submit" id="submitBtn"><span>Secure Sign In</span><i class="fa-solid fa-chevron-right" style="font-size:14px;"></i></button>
        </form>
        <div class="footer-link">New here? <a href="/signup">Create an account</a></div>
    </div>
    <script>
        function togglePassword() {
            const input = document.getElementById('passInput');
            const icon = document.querySelector('.pass-toggle');
            if (input.type === 'password') { input.type = 'text'; icon.classList.replace('fa-eye-slash', 'fa-eye'); }
            else { input.type = 'password'; icon.classList.replace('fa-eye', 'fa-eye-slash'); }
        }
        async function handleAuth(e) {
            e.preventDefault();
            const btn = document.getElementById('submitBtn');
            const btnText = btn.querySelector('span');
            const btnIcon = btn.querySelector('i');
            btn.disabled = true;
            btnText.innerText = 'Verifying...';
            btnIcon.className = 'fa-solid fa-circle-notch fa-spin';
            try {
                const formData = new FormData(e.target);
                const response = await fetch('/login', { method: 'POST', body: formData });
                const data = await response.json();
                if (response.status === 200) {
                    Swal.fire({ icon: 'success', title: 'Identity Verified', text: 'Redirecting...', timer: 2000, showConfirmButton: false, customClass: { popup: 'swal2-ios-custom' } });
                    setTimeout(() => window.location.href = data.url, 1800);
                } else if (response.status === 403) {
                    Swal.fire({ icon: 'error', title: 'Access Restricted', text: data.msg || 'Account suspended.', showCancelButton: true, confirmButtonText: '<i class="fa-brands fa-telegram"></i> Appeal', cancelButtonText: 'Close', customClass: { popup: 'swal2-ios-custom' } }).then((result) => { if (result.isConfirmed) window.open('https://t.me/DRAGONX1M', '_blank'); });
                    reset();
                } else {
                    Swal.fire({ icon: 'warning', title: 'Auth Failed', text: data.msg || 'Invalid credentials.', customClass: { popup: 'swal2-ios-custom' } });
                    reset();
                }
            } catch (err) {
                Swal.fire({ icon: 'error', title: 'System Error', text: 'Unable to reach the server.', customClass: { popup: 'swal2-ios-custom' } });
                reset();
            }
            function reset() { btn.disabled = false; btnText.innerText = 'Secure Sign In'; btnIcon.className = 'fa-solid fa-chevron-right'; }
        }
    </script>
</body>
</html>
'''

SIGNUP_PAGE = '''
<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=0">
    <title>🐉 DRAGON HOST | Create Account</title>
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/animate.css/4.1.1/animate.min.css"/>
    <script src="https://cdn.jsdelivr.net/npm/sweetalert2@11"></script>
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;600;800&display=swap');
        * { margin: 0; padding: 0; box-sizing: border-box; font-family: 'Plus Jakarta Sans', sans-serif; }
        :root { --bg: #050505; --card: rgba(18,18,22,0.7); --accent: #7c3aed; --border: rgba(255,255,255,0.08); --text-main: #ffffff; --text-dim: #a1a1aa; --glass: blur(12px); }
        body { background: var(--bg); color: var(--text-main); background-image: radial-gradient(circle at 0% 0%, rgba(124,58,237,0.1) 0%, transparent 40%), radial-gradient(circle at 100% 100%, rgba(0,212,255,0.1) 0%, transparent 40%); height: 100vh; display: flex; align-items: center; justify-content: center; padding: 20px; }
        .signup-box { background: var(--card); backdrop-filter: var(--glass); padding: 30px; border-radius: 24px; border: 1px solid var(--border); width: 100%; max-width: 450px; box-shadow: 0 20px 50px rgba(0,0,0,0.5); }
        .logo-area { text-align: center; margin-bottom: 25px; }
        .logo-icon { background: linear-gradient(135deg, #7c3aed, #00d4ff); width: 45px; height: 45px; border-radius: 12px; display: inline-flex; align-items: center; justify-content: center; color: white; margin-bottom: 10px; font-size: 20px; }
        h2 { margin: 0; font-weight: 800; letter-spacing: -1px; }
        p { color: var(--text-dim); font-size: 13px; margin-top: 5px; }
        .form-group { margin-bottom: 15px; text-align: left; }
        .form-group label { display: block; font-size: 11px; font-weight: 700; color: var(--text-dim); margin-bottom: 6px; text-transform: uppercase; }
        .input-row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
        input[type="text"], input[type="email"], input[type="password"] { width: 100%; padding: 12px 15px; background: rgba(255,255,255,0.05); border: 1px solid var(--border); border-radius: 12px; color: white; font-size: 14px; transition: 0.3s; }
        input:focus { border-color: var(--accent); background: rgba(255,255,255,0.08); }
        .file-btn { background: rgba(255,255,255,0.05); border: 1px dashed var(--border); padding: 10px; border-radius: 12px; width: 100%; color: var(--text-dim); font-size: 12px; cursor: pointer; text-align: center; }
        .btn-signup { width: 100%; padding: 14px; background: var(--accent); color: white; border: none; border-radius: 12px; font-weight: 800; font-size: 14px; margin-top: 10px; cursor: pointer; transition: 0.3s; box-shadow: 0 10px 20px rgba(124,58,237,0.3); }
        .btn-signup:hover { transform: translateY(-2px); box-shadow: 0 15px 25px rgba(124,58,237,0.4); }
        .footer-text { text-align: center; margin-top: 20px; font-size: 13px; color: var(--text-dim); }
        .footer-text a { color: var(--accent); text-decoration: none; font-weight: 700; }
    </style>
</head>
<body>
<div class="signup-box animate__animated animate__fadeInUp">
    <div class="logo-area">
        <div class="logo-icon"><i class="fas fa-dragon"></i></div>
        <h2>Create Account</h2>
        <p>Join DRAGON HOST</p>
    </div>
    <form id="signupForm" enctype="multipart/form-data">
        <div class="input-row">
            <div class="form-group"><label>First Name</label><input type="text" name="fname" placeholder="John" required></div>
            <div class="form-group"><label>Last Name</label><input type="text" name="lname" placeholder="Doe" required></div>
        </div>
        <div class="form-group"><label>Username</label><input type="text" name="username" placeholder="johndoe123" required></div>
        <div class="form-group"><label>Email Address</label><input type="email" name="email" placeholder="name@example.com" required></div>
        <div class="input-row">
            <div class="form-group"><label>Password</label><input type="password" name="password" placeholder="••••••••" required></div>
            <div class="form-group"><label>Confirm</label><input type="password" name="confirm_password" placeholder="••••••••" required></div>
        </div>
        <div class="form-group">
            <label>Profile Picture (Optional)</label>
            <input type="file" name="pfp" id="pfp" style="display:none;" onchange="updateFileName(this)">
            <div class="file-btn" onclick="document.getElementById('pfp').click()" id="file-label"><i class="fas fa-image"></i> Click to upload photo</div>
        </div>
        <button type="submit" class="btn-signup">REGISTER NOW</button>
    </form>
    <div class="footer-text">Already have an account? <a href="/login">Login</a></div>
</div>
<script>
function updateFileName(input) {
    const label = document.getElementById('file-label');
    if (input.files.length > 0) {
        label.innerHTML = `<i class="fas fa-check"></i> ${input.files[0].name}`;
        label.style.borderColor = 'var(--success)';
        label.style.color = '#fff';
    }
}
document.getElementById('signupForm').onsubmit = async (e) => {
    e.preventDefault();
    const formData = new FormData(e.target);
    const btn = e.target.querySelector('button');
    const originalText = btn.innerText;
    btn.innerText = "CREATING ACCOUNT...";
    btn.disabled = true;
    try {
        const response = await fetch('/signup', { method: 'POST', body: formData });
        const result = await response.json();
        if (result.status === 'success') {
            Swal.fire({ title: 'Success!', text: 'Account created. You have 7 days free trial.', icon: 'success', background: '#1c1c1e', color: '#fff', confirmButtonColor: '#7c3aed' }).then(() => { window.location.href = result.url; });
        } else {
            Swal.fire({ title: 'Error', text: result.msg, icon: 'error', background: '#1c1c1e', color: '#fff' });
            btn.innerText = originalText;
            btn.disabled = false;
        }
    } catch (error) { btn.innerText = originalText; btn.disabled = false; }
};
</script>
</body>
</html>
'''

DASHBOARD_PAGE = '''
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=0">
    <title>🐉 DRAGON HOST • Dashboard</title>
    <link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>🐉</text></svg>">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.12/codemirror.min.css">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.12/theme/dracula.min.css">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/animate.css/4.1.1/animate.min.css"/>
    <script src="https://cdn.jsdelivr.net/npm/sweetalert2@11"></script>
    <script src="https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.12/codemirror.min.js"></script>
    <script src="https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.12/mode/python/python.min.js"></script>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500&display=swap');
        :root { --bg: #09090f; --sidebar-bg: #0d0d14; --card: rgba(18,18,26,0.8); --accent: #7c3aed; --accent2: #00d4ff; --accent-glow: rgba(124,58,237,0.3); --border: rgba(255,255,255,0.06); --text-main: #ffffff; --text-dim: #8a8a94; --glass: blur(16px); --terminal-bg: #0a0a0e; --radius: 16px; }
        * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; margin: 0; padding: 0; }
        body { font-family: 'Plus Jakarta Sans', sans-serif; background: var(--bg); color: var(--text-main); min-height: 100vh; display: flex; overflow: hidden; }
        .sidebar { width: 240px; background: var(--sidebar-bg); border-right: 1px solid var(--border); height: 100vh; position: sticky; top: 0; padding: 24px 16px; display: flex; flex-direction: column; flex-shrink: 0; overflow-y: auto; z-index: 100; backdrop-filter: blur(10px); }
        .sidebar-brand { display: flex; align-items: center; gap: 12px; font-weight: 800; font-size: 22px; letter-spacing: -1px; padding-bottom: 28px; border-bottom: 1px solid var(--border); margin-bottom: 20px; }
        .sidebar-brand i { font-size: 28px; background: linear-gradient(135deg, #7c3aed, #00d4ff); -webkit-background-clip: text; -webkit-text-fill-color: transparent; }
        .sidebar-brand span { color: #fff; }
        .sidebar-brand span:last-child { color: var(--accent); -webkit-text-fill-color: var(--accent); }
        .nav-item { display: flex; align-items: center; gap: 14px; padding: 12px 16px; border-radius: 12px; color: var(--text-dim); cursor: pointer; transition: 0.25s; font-weight: 600; font-size: 14px; margin-bottom: 4px; }
        .nav-item:hover { background: rgba(255,255,255,0.04); color: #fff; }
        .nav-item.active { background: rgba(124,58,237,0.12); color: var(--accent); }
        .nav-item i { width: 20px; font-size: 16px; }
        .sidebar-footer { margin-top: auto; padding-top: 20px; border-top: 1px solid var(--border); font-size: 12px; color: var(--text-dim); }
        .main { flex: 1; padding: 24px 28px; overflow-y: auto; height: 100vh; background-image: radial-gradient(circle at 20% 0%, rgba(124,58,237,0.06) 0%, transparent 50%); }
        .stats-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 16px; margin-bottom: 28px; }
        .stat-card { background: var(--card); border: 1px solid var(--border); border-radius: var(--radius); padding: 18px 20px; backdrop-filter: var(--glass); transition: 0.3s; }
        .stat-card:hover { border-color: var(--accent); transform: translateY(-2px); }
        .stat-card .label { font-size: 12px; color: var(--text-dim); font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; }
        .stat-card .value { font-size: 26px; font-weight: 800; margin-top: 4px; }
        .stat-card .value small { font-size: 14px; font-weight: 400; color: var(--text-dim); }
        .topbar-actions { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; flex-wrap: wrap; gap: 12px; }
        .topbar-actions h2 { font-size: 22px; font-weight: 800; }
        .topbar-actions .search-box { display: flex; align-items: center; background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 6px 16px; gap: 10px; }
        .topbar-actions .search-box input { background: transparent; border: none; color: #fff; padding: 8px 0; outline: none; font-size: 14px; width: 180px; }
        .topbar-actions .search-box input::placeholder { color: var(--text-dim); }
        .btn { padding: 10px 18px; border-radius: 12px; border: none; font-weight: 700; cursor: pointer; display: inline-flex; align-items: center; gap: 8px; font-size: 13px; transition: 0.25s; }
        .btn:active { transform: scale(0.95); }
        .btn-primary { background: linear-gradient(135deg, #7c3aed, #00d4ff); color: white; box-shadow: 0 4px 20px var(--accent-glow); }
        .btn-primary:hover { box-shadow: 0 8px 30px var(--accent-glow); transform: translateY(-2px); }
        .btn-gray { background: rgba(255,255,255,0.05); color: #fff; border: 1px solid var(--border); }
        .btn-gray:hover { background: rgba(255,255,255,0.08); }
        .srv-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 16px; margin-bottom: 28px; }
        .srv-card { background: var(--card); border: 1px solid var(--border); border-radius: var(--radius); padding: 18px 20px; backdrop-filter: var(--glass); transition: 0.3s; cursor: pointer; }
        .srv-card:hover { border-color: var(--accent); transform: translateY(-3px); box-shadow: 0 8px 30px rgba(0,0,0,0.3); }
        .srv-card .top { display: flex; justify-content: space-between; align-items: flex-start; }
        .srv-card .name { font-weight: 700; font-size: 17px; }
        .srv-card .status { font-size: 11px; padding: 4px 12px; border-radius: 20px; font-weight: 600; }
        .srv-card .status.online { background: rgba(50,215,75,0.15); color: #32d74b; }
        .srv-card .status.offline { background: rgba(255,69,58,0.12); color: #ff453a; }
        .srv-card .meta { display: flex; gap: 16px; margin-top: 12px; font-size: 12px; color: var(--text-dim); }
        .srv-card .meta span { display: flex; align-items: center; gap: 4px; }
        .srv-card .lang-tag { font-size: 10px; background: rgba(124,58,237,0.15); color: var(--accent); padding: 2px 10px; border-radius: 12px; font-weight: 600; }
        .charts-row { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin-bottom: 28px; }
        .chart-box { background: var(--card); border: 1px solid var(--border); border-radius: var(--radius); padding: 18px 20px; backdrop-filter: var(--glass); }
        .chart-box h4 { font-size: 13px; color: var(--text-dim); font-weight: 600; margin-bottom: 12px; letter-spacing: 0.5px; }
        .chart-box canvas { max-height: 100px; max-width: 100%; }
        #console-wrapper { background: var(--terminal-bg); border-radius: var(--radius); border: 1px solid #1e1e24; overflow: hidden; margin-bottom: 16px; }
        .terminal-header { background: #121216; padding: 8px 16px; border-bottom: 1px solid #1e1e24; display: flex; justify-content: space-between; align-items: center; font-family: 'JetBrains Mono'; font-size: 11px; color: var(--text-dim); }
        .terminal-header .actions { display: flex; gap: 12px; }
        .terminal-header .actions span { cursor: pointer; }
        .terminal-header .actions span:hover { color: #fff; }
        #console { height: 220px; padding: 14px; overflow-y: auto; font-family: 'JetBrains Mono', monospace; font-size: 12px; line-height: 1.6; color: #c8c8c8; }
        .terminal-input-area { background: #0e0e12; padding: 8px 16px; border-top: 1px solid #1e1e24; display: flex; align-items: center; gap: 10px; }
        .terminal-input-area input { background: transparent; border: none; color: #32d74b; flex: 1; font-family: 'JetBrains Mono'; font-size: 13px; outline: none; }
        .log-line { margin-bottom: 2px; }
        .log-time { color: #5c6370; margin-right: 8px; }
        .log-info { color: #61afef; }
        .log-warn { color: #e5c07b; }
        .log-error { color: #e06c75; }
        .file-manager { background: var(--card); border-radius: var(--radius); border: 1px solid var(--border); overflow: hidden; }
        .file-header { padding: 14px 18px; background: rgba(255,255,255,0.02); border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
        .file-header .breadcrumb { font-size: 13px; color: var(--text-dim); display: flex; align-items: center; gap: 6px; }
        .file-header .breadcrumb span { cursor: pointer; color: var(--text-main); }
        .file-header .breadcrumb span:hover { color: var(--accent); }
        .file-header .actions { display: flex; gap: 8px; }
        .file-item { display: flex; justify-content: space-between; align-items: center; padding: 10px 18px; border-bottom: 1px solid var(--border); cursor: pointer; transition: 0.2s; }
        .file-item:hover { background: rgba(255,255,255,0.02); }
        .file-item .info { display: flex; align-items: center; gap: 12px; }
        .file-item .info i { width: 18px; color: var(--text-dim); }
        .file-item .info .fname { font-size: 13px; }
        .file-item .info .fmeta { font-size: 11px; color: var(--text-dim); }
        .file-item .actions { display: flex; gap: 8px; }
        .menu-overlay { position: fixed; inset: 0; background: rgba(0,0,0,0.7); display: none; z-index: 5000; align-items: center; justify-content: center; backdrop-filter: blur(6px); }
        .menu-content { background: #1a1a22; width: 260px; border-radius: 20px; border: 1px solid var(--border); overflow: hidden; }
        .menu-item { padding: 14px 20px; color: #fff; cursor: pointer; display: flex; align-items: center; gap: 12px; border-bottom: 1px solid rgba(255,255,255,0.03); transition: 0.2s; }
        .menu-item:hover { background: rgba(255,255,255,0.04); }
        .menu-item.danger { color: #ff453a; }
        #editor { display:none; position:fixed; inset:0; background:var(--bg); z-index:6000; padding:20px; flex-direction:column; }
        #editor .ed-header { display:flex; justify-content:space-between; align-items:center; margin-bottom:16px; flex-wrap:wrap; gap:10px; }
        #editor .ed-header .file-name { font-family:'JetBrains Mono'; font-size:14px; color:var(--text-dim); }
        .CodeMirror { height: calc(100vh - 120px); border-radius: 12px; font-size: 14px; }
        @media (max-width: 820px) { .sidebar { width: 68px; padding: 16px 8px; } .sidebar-brand span { display: none; } .sidebar-brand { justify-content: center; } .nav-item span { display: none; } .nav-item { justify-content: center; padding: 12px; } .sidebar-footer { display: none; } .main { padding: 16px; } .charts-row { grid-template-columns: 1fr; } .stats-grid { grid-template-columns: 1fr 1fr; } .srv-grid { grid-template-columns: 1fr; } }
        @media (max-width: 480px) { .stats-grid { grid-template-columns: 1fr; } .topbar-actions .search-box input { width: 120px; } .sidebar { display: none; } .main { padding: 12px; } }
        ::-webkit-scrollbar { width: 4px; }
        ::-webkit-scrollbar-track { background: transparent; }
        ::-webkit-scrollbar-thumb { background: var(--accent); border-radius: 10px; }
    </style>
</head>
<body>
<div class="sidebar">
    <div class="sidebar-brand"><i class="fas fa-dragon"></i><span>DRAGON</span><span>HOST</span></div>
    <div class="nav-item active"><i class="fas fa-th-large"></i><span>Dashboard</span></div>
    <div class="nav-item"><i class="fas fa-server"></i><span>Servers</span></div>
    <div class="nav-item"><i class="fas fa-folder"></i><span>File Manager</span></div>
    <div class="nav-item"><i class="fas fa-terminal"></i><span>Console</span></div>
    <div class="nav-item"><i class="fas fa-chart-bar"></i><span>Statistics</span></div>
    <div class="nav-item"><i class="fas fa-users"></i><span>Users</span></div>
    <div class="nav-item"><i class="fas fa-credit-card"></i><span>Billing</span></div>
    <div class="nav-item"><i class="fas fa-cog"></i><span>Settings</span></div>
    <div class="sidebar-footer">DRAGON HOST v3.0</div>
</div>
<div class="main" id="homeView">
    <div class="stats-grid" id="statsGrid">
        <div class="stat-card"><div class="label">CPU Usage</div><div class="value" id="cpuStat">0<small>%</small></div></div>
        <div class="stat-card"><div class="label">RAM Usage</div><div class="value" id="ramStat">0<small>%</small></div></div>
        <div class="stat-card"><div class="label">Storage</div><div class="value" id="storageStat">0<small>GB</small></div></div>
        <div class="stat-card"><div class="label">Network</div><div class="value" id="networkStat">0<small>Mbps</small></div></div>
    </div>
    <div class="topbar-actions">
        <h2>Instances</h2>
        <div style="display:flex; gap:12px; align-items:center; flex-wrap:wrap;">
            <div class="search-box"><i class="fas fa-search" style="color:var(--text-dim);"></i><input type="text" placeholder="Search server..." id="searchInput" oninput="filterServers()"></div>
            <button class="btn btn-primary" onclick="createServer()"><i class="fas fa-plus"></i> Create</button>
        </div>
    </div>
    <div class="srv-grid" id="srvList"></div>
    <div class="charts-row">
        <div class="chart-box"><h4>CPU & RAM</h4><canvas id="cpuChart"></canvas></div>
        <div class="chart-box"><h4>Network & Disk</h4><canvas id="netChart"></canvas></div>
    </div>
    <div id="manageView" style="display:none;">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:16px; flex-wrap:wrap; gap:10px;">
            <div style="display:flex; align-items:center; gap:14px;">
                <button class="btn btn-gray" onclick="backToHome()"><i class="fas fa-arrow-left"></i> Back</button>
                <span id="vSrvName" style="font-weight:700; font-size:18px;"></span>
                <span id="vUptime" style="font-size:12px; font-family:'JetBrains Mono'; color:var(--text-dim);">OFFLINE</span>
            </div>
            <div style="display:flex; gap:8px;">
                <button class="btn btn-primary" onclick="srvAction('start')" style="padding:8px 14px;"><i class="fas fa-play"></i> Start</button>
                <button class="btn btn-gray" onclick="srvAction('restart')" style="padding:8px 14px;"><i class="fas fa-sync"></i> Restart</button>
                <button class="btn btn-gray" onclick="srvAction('stop')" style="padding:8px 14px; color:#ff453a;"><i class="fas fa-stop"></i> Stop</button>
            </div>
        </div>
        <div id="console-wrapper">
            <div class="terminal-header">
                <span><i class="fas fa-terminal"></i> CONSOLE</span>
                <div class="actions">
                    <span onclick="clearConsole()"><i class="fas fa-eraser"></i> Clear</span>
                    <span onclick="downloadLogs()"><i class="fas fa-download"></i> Logs</span>
                </div>
            </div>
            <div id="console"></div>
            <div class="terminal-input-area">
                <span style="color:var(--accent); font-weight:bold;">$</span>
                <input type="text" id="termCmd" placeholder="Type a command..." onkeydown="if(event.key==='Enter') sendConsoleCommand()">
            </div>
        </div>
        <div class="file-manager">
            <div class="file-header">
                <div class="breadcrumb" id="breadcrumb"><i class="fas fa-folder"></i> <span onclick="navigateTo('')">root</span></div>
                <div class="actions">
                    <button class="btn btn-gray" style="padding:4px 12px;" onclick="document.getElementById('fUp').click()"><i class="fas fa-upload"></i></button>
                    <button class="btn btn-gray" style="padding:4px 12px;" onclick="createNew('file')"><i class="fas fa-plus"></i></button>
                    <input type="file" id="fUp" hidden onchange="uploadFile(this)">
                </div>
            </div>
            <div id="fileList"></div>
        </div>
    </div>
</div>
<div class="menu-overlay" id="menuOverlay" onclick="this.style.display='none'">
    <div class="menu-content" onclick="event.stopPropagation()">
        <div class="menu-item" id="btnEdit"><i class="fas fa-edit"></i> Edit File</div>
        <div class="menu-item" id="btnRename"><i class="fas fa-pen"></i> Rename</div>
        <div class="menu-item" id="btnZip"><i class="fas fa-file-archive"></i> Archive</div>
        <div class="menu-item" id="btnUnzip"><i class="fas fa-box-open"></i> Unzip</div>
        <div class="menu-item danger" id="btnDelete"><i class="fas fa-trash"></i> Delete</div>
    </div>
</div>
<div id="editor">
    <div class="ed-header">
        <span class="file-name" id="edFile">file.py</span>
        <div style="display:flex; gap:10px;">
            <button class="btn btn-gray" onclick="closeEditor()">Close</button>
            <button class="btn btn-primary" onclick="saveFile()">Save Changes</button>
        </div>
    </div>
    <textarea id="edText"></textarea>
</div>
<script>
let curSrv = null, logItv = null, currentSubPath = "", editorInstance = null;
let cpuChartInstance = null, netChartInstance = null;

function updateStats() {
    fetch('/stats').then(r=>r.json()).then(d=>{
        document.getElementById('cpuStat').innerHTML = d.cpu + '<small>%</small>';
        document.getElementById('ramStat').innerHTML = d.ram + '<small>%</small>';
        document.getElementById('storageStat').innerHTML = d.storage + '<small>GB</small>';
        document.getElementById('networkStat').innerHTML = d.network + '<small>Mbps</small>';
    }).catch(()=>{});
}
setInterval(updateStats, 3000); updateStats();

function initCharts() {
    const ctx1 = document.getElementById('cpuChart').getContext('2d');
    const ctx2 = document.getElementById('netChart').getContext('2d');
    cpuChartInstance = new Chart(ctx1, { type: 'line', data: { labels: ['0s','5s','10s','15s','20s','25s','30s'], datasets: [{ label: 'CPU', data: [0,0,0,0,0,0,0], borderColor: '#7c3aed', backgroundColor: 'rgba(124,58,237,0.1)', tension: 0.3, fill: true }, { label: 'RAM', data: [0,0,0,0,0,0,0], borderColor: '#00d4ff', backgroundColor: 'rgba(0,212,255,0.05)', tension: 0.3, fill: true }] }, options: { responsive: true, maintainAspectRatio: true, plugins: { legend: { labels: { color: '#8a8a94', font: { size: 10 } } } }, scales: { x: { ticks: { color: '#8a8a94', font: { size: 8 } } }, y: { ticks: { color: '#8a8a94', font: { size: 8 } } } } } });
    netChartInstance = new Chart(ctx2, { type: 'line', data: { labels: ['0s','5s','10s','15s','20s','25s','30s'], datasets: [{ label: 'Network', data: [0,0,0,0,0,0,0], borderColor: '#f59e0b', backgroundColor: 'rgba(245,158,11,0.05)', tension: 0.3, fill: true }, { label: 'Disk', data: [0,0,0,0,0,0,0], borderColor: '#10b981', backgroundColor: 'rgba(16,185,129,0.05)', tension: 0.3, fill: true }] }, options: { responsive: true, maintainAspectRatio: true, plugins: { legend: { labels: { color: '#8a8a94', font: { size: 10 } } } }, scales: { x: { ticks: { color: '#8a8a94', font: { size: 8 } } }, y: { ticks: { color: '#8a8a94', font: { size: 8 } } } } } });
    updateCharts();
}
function updateCharts() {
    if (!cpuChartInstance) return;
    fetch('/chart-data').then(r=>r.json()).then(d=>{
        cpuChartInstance.data.datasets[0].data = d.cpu;
        cpuChartInstance.data.datasets[1].data = d.ram;
        cpuChartInstance.update();
        netChartInstance.data.datasets[0].data = d.network;
        netChartInstance.data.datasets[1].data = d.disk;
        netChartInstance.update();
    }).catch(()=>{});
}
setInterval(updateCharts, 5000);

function loadSrv() {
    fetch('/servers').then(r=>r.json()).then(d=>{
        document.getElementById('srvList').innerHTML = d.servers.map(s => `
            <div class="srv-card animate__animated animate__fadeInUp" onclick='openSrv(${JSON.stringify(s)})'>
                <div class="top">
                    <span class="name">${s.name}</span>
                    <span class="status ${s.online?'online':'offline'}">${s.online?'● ONLINE':'● OFFLINE'}</span>
                </div>
                <div style="font-size:12px; color:var(--text-dim); margin-top:4px;">${s.folder}</div>
                <div class="meta">
                    <span><i class="fas fa-microchip"></i> ${s.cpu || '0%'}</span>
                    <span><i class="fas fa-memory"></i> ${s.ram || '0%'}</span>
                    <span><i class="fas fa-clock"></i> ${s.uptime || '0s'}</span>
                    <span class="lang-tag">${s.lang || 'Python'}</span>
                </div>
                ${s.expired ? '<div style="color:#ff453a;font-size:11px;margin-top:8px;">⚠️ EXPIRED</div>' : ''}
                ${s.expire_date ? '<div style="color:#ff9f0a;font-size:10px;margin-top:4px;">Expires: '+s.expire_date+'</div>' : ''}
            </div>
        `).join('');
    });
}

function filterServers() {
    const q = document.getElementById('searchInput').value.toLowerCase();
    document.querySelectorAll('.srv-card').forEach(c => { c.style.display = c.innerText.toLowerCase().includes(q) ? '' : 'none'; });
}

function openSrv(s) {
    curSrv = s;
    document.getElementById('homeView').querySelector('.stats-grid').style.display = 'none';
    document.getElementById('homeView').querySelector('.topbar-actions').style.display = 'none';
    document.getElementById('homeView').querySelector('.srv-grid').style.display = 'none';
    document.getElementById('homeView').querySelector('.charts-row').style.display = 'none';
    document.getElementById('manageView').style.display = 'block';
    document.getElementById('vSrvName').innerText = s.name;
    currentSubPath = "";
    loadFiles();
    startLogs();
}

function backToHome() {
    document.getElementById('manageView').style.display = 'none';
    document.getElementById('homeView').querySelector('.stats-grid').style.display = 'grid';
    document.getElementById('homeView').querySelector('.topbar-actions').style.display = 'flex';
    document.getElementById('homeView').querySelector('.srv-grid').style.display = 'grid';
    document.getElementById('homeView').querySelector('.charts-row').style.display = 'grid';
    if (logItv) clearInterval(logItv);
}

function startLogs() {
    if(logItv) clearInterval(logItv);
    logItv = setInterval(async () => {
        if(!curSrv) return;
        const r = await fetch(`/server/log/${curSrv.folder}`); const d = await r.json();
        const c = document.getElementById('console');
        if(d.log && d.log !== c.getAttribute('data-raw')) {
            c.setAttribute('data-raw', d.log);
            c.innerHTML = d.log.split('\n').filter(l => l.trim()).map(l => {
                let cls = '';
                if (l.includes('ERROR')) cls = 'log-error';
                else if (l.includes('WARN')) cls = 'log-warn';
                else if (l.includes('INFO')) cls = 'log-info';
                return `<div class="log-line"><span class="log-time">[${new Date().toLocaleTimeString()}]</span><span class="${cls}">${l}</span></div>`;
            }).join('');
            c.scrollTop = c.scrollHeight;
        }
        document.getElementById('vUptime').innerText = d.online ? 'UPTIME: ' + d.uptime : 'OFFLINE';
    }, 1000);
}

function clearConsole() { document.getElementById('console').innerHTML = ''; document.getElementById('console').setAttribute('data-raw', ''); }
function downloadLogs() {
    const log = document.getElementById('console').innerText;
    const blob = new Blob([log], {type: 'text/plain'});
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'console.log';
    a.click();
}
function sendConsoleCommand() {
    const cmd = document.getElementById('termCmd').value;
    if(cmd) { fetch(`/server/command/${curSrv.folder}`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({command:cmd})}); document.getElementById('termCmd').value=''; }
}

async function loadFiles() {
    const r = await fetch(`/files/list/${curSrv.folder}?path=${currentSubPath}`); const d = await r.json();
    const bread = document.getElementById('breadcrumb');
    const parts = currentSubPath.split('/').filter(p => p);
    bread.innerHTML = `<i class="fas fa-folder"></i> <span onclick="navigateTo('')">root</span>` + parts.map((p,i) => ` <i class="fas fa-chevron-right" style="font-size:10px;color:var(--text-dim);"></i> <span onclick="navigateTo('${parts.slice(0,i+1).join('/')}')">${p}</span>`).join('');
    document.getElementById('fileList').innerHTML = d.map(f => `
        <div class="file-item" onclick="${f.is_dir ? `navigateTo('${currentSubPath}${currentSubPath?'/':''}${f.name}')` : ''}">
            <div class="info">
                <i class="fas ${f.is_dir?'fa-folder':'fa-file'}"></i>
                <div><div class="fname">${f.name}</div><div class="fmeta">${f.size || '0 B'} • ${f.modified || ''}</div></div>
            </div>
            <div class="actions">
                ${!f.is_dir ? `<i class="fas fa-edit" onclick="event.stopPropagation();editFile('${f.name}')"></i>` : ''}
                <i class="fas fa-ellipsis-v" onclick="event.stopPropagation();openFileMenu('${f.name}', ${f.is_zip||false}, ${f.is_dir||false})"></i>
            </div>
        </div>`).join('');
}

function navigateTo(path) { currentSubPath = path || ''; loadFiles(); }

function openFileMenu(name, isZip, isDir) {
    document.getElementById('btnEdit').style.display = isDir ? 'none' : 'flex';
    document.getElementById('btnUnzip').style.display = isZip ? 'flex' : 'none';
    document.getElementById('btnZip').style.display = isDir ? 'flex' : 'none';
    document.getElementById('btnEdit').onclick = () => editFile(name);
    document.getElementById('btnUnzip').onclick = () => unzipAction(name);
    document.getElementById('btnZip').onclick = () => zipAction(name);
    document.getElementById('btnDelete').onclick = () => deleteFile(name);
    document.getElementById('btnRename').onclick = () => renameFile(name);
    document.getElementById('menuOverlay').style.display = 'flex';
}

async function unzipAction(name) {
    Swal.fire({title:'Extracting...', allowOutsideClick:false, didOpen:()=>Swal.showLoading()});
    const res = await fetch(`/files/unzip/${curSrv.folder}`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name, path:currentSubPath})});
    const d = await res.json(); Swal.close();
    if(d.status==='success'){ loadFiles(); notify("Extracted!"); } else { Swal.fire('Error', d.msg, 'error'); }
}

async function zipAction(name) {
    Swal.fire({title:'Archiving...', allowOutsideClick:false, didOpen:()=>Swal.showLoading()});
    const res = await fetch(`/files/zip/${curSrv.folder}`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name, path:currentSubPath})});
    const d = await res.json(); Swal.close();
    if(d.status==='success'){ loadFiles(); notify("Archived!"); } else { Swal.fire('Error', d.msg, 'error'); }
}

async function srvAction(a) { await fetch(`/server/action/${curSrv.folder}/${a}`, {method:'POST'}); }

async function createServer() {
    const {value:n} = await Swal.fire({title:'Create Server', input:'text', inputPlaceholder:'Server name...'});
    if(n){ await fetch('/add',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:n})}); loadSrv(); }
}

async function editFile(n) {
    const res = await fetch(`/files/read/${curSrv.folder}?name=${n}&path=${currentSubPath}`);
    const data = await res.json();
    document.getElementById('edFile').innerText = n;
    document.getElementById('edText').value = data.content || '';
    document.getElementById('editor').style.display = 'flex';
    if(!editorInstance) { editorInstance = CodeMirror.fromTextArea(document.getElementById('edText'), { mode: "python", theme: "dracula", lineNumbers: true }); }
    else { editorInstance.setValue(data.content || ''); }
    setTimeout(() => editorInstance.refresh(), 100);
}

async function saveFile() {
    const n = document.getElementById('edFile').innerText;
    const c = editorInstance.getValue();
    await fetch(`/files/save/${curSrv.folder}`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name:n, content:c, path:currentSubPath})});
    closeEditor(); notify("Saved");
}

async function uploadFile(input) {
    if(!input.files[0]) return;
    let fd = new FormData(); fd.append("file", input.files[0]); fd.append("path", currentSubPath);
    await fetch(`/files/upload/${curSrv.folder}`, {method:'POST', body:fd}); loadFiles(); notify("Uploaded");
}

async function createNew(type) {
    const {value:n} = await Swal.fire({title:'New '+type, input:'text'});
    if(n){
        const url = type==='file' ? `/files/create-file/${curSrv.folder}` : `/files/create-folder/${curSrv.folder}`;
        await fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name:n, path:currentSubPath})});
        loadFiles();
    }
}

async function deleteFile(n) {
    const res = await Swal.fire({title:'Delete?', text:n, icon:'warning', showCancelButton:true});
    if(res.isConfirmed) {
        await fetch(`/files/delete-bulk/${curSrv.folder}`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({names:[n], path:currentSubPath})});
        loadFiles();
    }
}

async function renameFile(n) {
    const {value:newName} = await Swal.fire({title:'Rename', input:'text', inputValue:n});
    if(newName && newName !== n) {
        await fetch(`/files/rename/${curSrv.folder}`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({old:n, new:newName, path:currentSubPath})});
        loadFiles();
    }
}

function closeEditor() { document.getElementById('editor').style.display = 'none'; }
function notify(t) { Swal.fire({toast:true, position:'top-end', timer:2000, title:t, showConfirmButton:false, icon:'success'}); }

document.addEventListener('DOMContentLoaded', () => { loadSrv(); initCharts(); });
</script>
</body>
</html>
'''

ADMIN_PANEL_PAGE = '''
<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=0">
    <title>🐉 DRAGON HOST | Admin Authority</title>
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.1/css/all.min.css">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/animate.css/4.1.1/animate.min.css"/>
    <script src="https://cdn.jsdelivr.net/npm/sweetalert2@11"></script>
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@300;500;700;800&display=swap');
        :root { --bg: #000000; --card: rgba(28,28,30,0.7); --accent: #7c3aed; --blue: #007aff; --green: #34c759; --orange: #ff9f0a; --border: rgba(255,255,255,0.1); --glass: blur(25px) saturate(180%); }
        body { background: var(--bg); color: #fff; font-family: 'Plus Jakarta Sans', sans-serif; margin: 0; padding-bottom: 50px; }
        .navbar { background: rgba(0,0,0,0.5); backdrop-filter: var(--glass); border-bottom: 0.5px solid var(--border); padding: 15px 20px; display: flex; justify-content: space-between; align-items: center; position: sticky; top: 0; z-index: 1000; }
        .container { max-width: 800px; margin: auto; padding: 20px; }
        .monitor-grid { display: grid; grid-template-columns: repeat(2,1fr); gap: 12px; margin-bottom: 25px; }
        .stat-pill { background: var(--card); border: 0.5px solid var(--border); padding: 15px; border-radius: 20px; }
        .stat-label { font-size: 10px; color: #8e8e93; font-weight: 700; text-transform: uppercase; }
        .stat-value { font-size: 18px; font-weight: 800; display: block; margin-top: 4px; }
        .dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; margin-right: 5px; }
        .dot-online { background: var(--green); box-shadow: 0 0 10px var(--green); animation: pulse 2s infinite; }
        .dot-suspended { background: var(--orange); }
        @keyframes pulse { 0% { opacity:1; } 50% { opacity:0.4; } 100% { opacity:1; } }
        .user-card { background: var(--card); border-radius: 22px; padding: 18px; margin-bottom: 15px; border: 0.5px solid var(--border); }
        .u-top { display: flex; align-items: center; gap: 15px; }
        .u-avatar { width: 44px; height: 44px; border-radius: 12px; background: linear-gradient(135deg, #1c1c1e, #2c2c2e); display: flex; align-items: center; justify-content: center; font-weight: 800; }
        .badge-row { margin-top: 8px; display: flex; gap: 5px; }
        .ios-badge { font-size: 9px; font-weight: 800; padding: 3px 8px; border-radius: 6px; text-transform: uppercase; }
        .badge-limit { background: rgba(0,122,255,0.1); color: var(--blue); }
        .badge-active { background: rgba(52,199,89,0.1); color: var(--green); }
        .badge-banned { background: rgba(255,59,48,0.1); color: var(--accent); }
        .badge-premium { background: rgba(255,215,0,0.15); color: #ffd700; }
        .actions { display: grid; grid-template-columns: repeat(5,1fr); gap: 6px; margin-top: 15px; border-top: 0.5px solid var(--border); padding-top: 15px; }
        .ios-btn { background: rgba(255,255,255,0.05); border: none; border-radius: 12px; padding: 10px 0; color: #fff; cursor: pointer; display: flex; flex-direction: column; align-items: center; gap: 4px; font-size: 10px; }
        .ios-btn span { font-size: 8px; font-weight: 700; }
    </style>
</head>
<body>
<nav class="navbar">
    <div style="font-weight:800; font-size:18px;">🐉 DRAGON Authority</div>
    <div style="display:flex; gap:10px;">
        <button class="ios-btn" style="flex-direction:row; padding:8px 15px; background:var(--orange); border-radius:20px;" onclick="setPremium()">
            <i class="fa-solid fa-crown"></i> <span style="margin-left:5px;">Premium</span>
        </button>
        <button class="ios-btn" style="flex-direction:row; padding:8px 15px; background:var(--accent); border-radius:20px;" onclick="createUser()">
            <i class="fa-solid fa-plus"></i> <span style="margin-left:5px;">New</span>
        </button>
    </div>
</nav>
<div class="container">
    <div class="monitor-grid">
        <div class="stat-pill"><span class="stat-label">Active Nodes</span><span class="stat-value"><span class="dot dot-online"></span> <span id="onlineCount">0</span> Online</span></div>
        <div class="stat-pill"><span class="stat-label">Total Servers</span><span class="stat-value" id="totalSrvCount">0</span></div>
        <div class="stat-pill"><span class="stat-label">Suspended</span><span class="stat-value"><span class="dot dot-suspended"></span> <span id="suspendedCount">0</span> Users</span></div>
        <div class="stat-pill"><span class="stat-label">CPU Usage</span><span class="stat-value" id="cpuVal">0%</span></div>
    </div>
    <div id="userList"></div>
</div>
<script>
async function loadData() {
    try {
        const r = await fetch('/admin/stats');
        const d = await r.json();
        document.getElementById('cpuVal').innerText = d.sys_cpu || "0%";
        let totalSrv=0, onlineSrv=0, bannedUsers=0;
        const list = document.getElementById('userList');
        list.innerHTML = d.users.map(u => {
            totalSrv += u.srv_count;
            onlineSrv += u.active_srvs;
            if(u.status === 'banned') bannedUsers++;
            const limit = u.server_limit !== undefined ? u.server_limit : 1;
            return `
            <div class="user-card animate__animated animate__fadeIn">
                <div class="u-top">
                    <div class="u-avatar">${u.fname[0]}</div>
                    <div style="flex:1">
                        <h4 style="margin:0;">${u.fname}</h4>
                        <div class="badge-row">
                            <span class="ios-badge badge-limit">Limit: ${limit}</span>
                            <span class="ios-badge ${u.status === 'active' ? 'badge-active' : 'badge-banned'}">${u.status}</span>
                            ${u.is_premium ? '<span class="ios-badge badge-premium">👑 Premium</span>' : ''}
                        </div>
                    </div>
                    <div style="text-align:right; font-size:11px; font-weight:700;">
                        <div style="color:var(--green)">${u.active_srvs} ON</div>
                        <div style="color:#8e8e93">${u.srv_count} TOTAL</div>
                    </div>
                </div>
                <div class="actions">
                    <button class="ios-btn" onclick="editPermissions(${u.id}, '${u.role}', ${limit}, '${u.status}')"><i class="fa-solid fa-sliders"></i><span>Limit</span></button>
                    ${u.status === 'active' ? `<button class="ios-btn" style="color:var(--accent)" onclick="toggleBan(${u.id}, 'banned')"><i class="fa-solid fa-user-slash"></i><span>Ban</span></button>` : `<button class="ios-btn" style="color:var(--green)" onclick="toggleBan(${u.id}, 'active')"><i class="fa-solid fa-user-check"></i><span>Unban</span></button>`}
                    <button class="ios-btn" onclick="setServerExpire(${u.id})"><i class="fa-solid fa-calendar"></i><span>Expire</span></button>
                    <button class="ios-btn" onclick="location.href='/admin/manage-user/${u.id}'"><i class="fa-solid fa-server"></i><span>Manage</span></button>
                    <button class="ios-btn" style="color:var(--accent)" onclick="deleteUser(${u.id})"><i class="fa-solid fa-trash"></i><span>Purge</span></button>
                </div>
            </div>`;
        }).join('');
        document.getElementById('onlineCount').innerText = onlineSrv;
        document.getElementById('totalSrvCount').innerText = totalSrv;
        document.getElementById('suspendedCount').innerText = bannedUsers;
    } catch(e) { console.error("Sync Error"); }
}
async function toggleBan(id, newStatus) {
    await fetch('/admin/user/update', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ user_id: id, status: newStatus, role: 'free', limit: 1 }) });
    loadData();
}
async function editPermissions(id, role, limit, status) {
    const { value: form } = await Swal.fire({
        title: 'Modify Permissions', background: '#1c1c1e', color: '#fff',
        html: `<input id="sw-limit" type="number" class="swal2-input" value="${limit}" style="background:#2c2c2e;color:white;border-radius:10px;"><select id="sw-role" class="swal2-input" style="background:#2c2c2e;color:white;border-radius:10px;"><option value="free" ${role==='free'?'selected':''}>Free</option><option value="premium" ${role==='premium'?'selected':''}>Premium</option></select>`,
        preConfirm: () => ({ user_id: id, limit: document.getElementById('sw-limit').value, role: document.getElementById('sw-role').value, status: status })
    });
    if(form) { await fetch('/admin/user/update', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(form) }); loadData(); }
}
async function createUser() {
    const { value: v } = await Swal.fire({
        title: 'New Identity', background: '#1c1c1e', color: '#fff',
        html: `<input id="n-name" class="swal2-input" placeholder="Full Name"><input id="n-email" class="swal2-input" placeholder="Email Address"><input id="n-pass" class="swal2-input" type="password" placeholder="Password"><input id="n-limit" type="number" class="swal2-input" placeholder="Server Limit" value="1">`,
        preConfirm: () => ({ name: document.getElementById('n-name').value, email: document.getElementById('n-email').value, pass: document.getElementById('n-pass').value, limit: document.getElementById('n-limit').value })
    });
    if(v) { await fetch('/admin/create-user', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(v) }); loadData(); }
}
async function deleteUser(id) {
    const res = await Swal.fire({ title: 'Purge User?', icon: 'warning', background: '#1c1c1e', color: '#fff', showCancelButton: true });
    if(res.isConfirmed) { await fetch(`/admin/delete-user/${id}`, { method: 'POST' }); loadData(); }
}
async function setPremium() {
    const { value: form } = await Swal.fire({
        title: 'Set Premium User', background: '#1c1c1e', color: '#fff',
        html: `
            <input id="p-user-id" type="number" class="swal2-input" placeholder="User ID">
            <input id="p-username" class="swal2-input" placeholder="Premium Username">
            <input id="p-password" class="swal2-input" type="password" placeholder="Premium Password">
            <input id="p-expire" type="date" class="swal2-input" placeholder="Expire Date">
        `,
        preConfirm: () => ({
            user_id: document.getElementById('p-user-id').value,
            premium_username: document.getElementById('p-username').value,
            premium_password: document.getElementById('p-password').value,
            premium_expire: document.getElementById('p-expire').value
        })
    });
    if(form) { await fetch('/admin/premium/user', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(form) }); loadData(); }
}
async function setServerExpire(userId) {
    const servers = await fetch('/servers').then(r=>r.json());
    const userServers = servers.servers.filter(s => s.user_id === userId);
    if(userServers.length === 0) { Swal.fire('No servers', 'This user has no servers', 'info'); return; }
    const serverOptions = userServers.map(s => `<option value="${s.id}">${s.name}</option>`).join('');
    const { value: form } = await Swal.fire({
        title: 'Set Server Expire Date', background: '#1c1c1e', color: '#fff',
        html: `
            <select id="s-server-id" class="swal2-input">${serverOptions}</select>
            <input id="s-expire" type="date" class="swal2-input" placeholder="Expire Date">
        `,
        preConfirm: () => ({
            server_id: document.getElementById('s-server-id').value,
            expire_date: document.getElementById('s-expire').value
        })
    });
    if(form) { await fetch(`/admin/server/expire/${form.server_id}`, { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ expire_date: form.expire_date }) }); loadData(); }
}
setInterval(loadData, 5000);
loadData();
</script>
</body>
</html>
'''

ADMIN_MANAGE_USER_PAGE = '''
<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=0">
    <title>🐉 DRAGON HOST | Manage User</title>
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <script src="https://cdn.jsdelivr.net/npm/sweetalert2@11"></script>
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;700;900&display=swap');
        :root { --bg: #050505; --card: rgba(255,255,255,0.03); --accent: #7c3aed; --blue: #007aff; --border: rgba(255,255,255,0.08); --danger: #ff3b30; --success: #32d74b; --warning: #ff9f0a; --glass: blur(20px) saturate(180%); --text-main: #ffffff; --text-muted: #86868b; }
        body { margin: 0; font-family: 'Inter', sans-serif; background: var(--bg); color: var(--text-main); background-image: radial-gradient(circle at 20% 20%, rgba(124,58,237,0.08), transparent 40%), radial-gradient(circle at 80% 80%, rgba(0,122,255,0.08), transparent 40%); min-height: 100vh; }
        .topbar { display: flex; align-items: center; justify-content: space-between; padding: 15px 20px; background: rgba(5,5,5,0.8); backdrop-filter: var(--glass); border-bottom: 1px solid var(--border); position: sticky; top: 0; z-index: 100; }
        .back-btn { width: 40px; height: 40px; border-radius: 12px; display: flex; align-items: center; justify-content: center; border: 1px solid var(--border); cursor: pointer; transition: 0.2s; background: rgba(255,255,255,0.05); color: #fff; }
        .back-btn:hover { background: #fff; color: #000; }
        .page-title { font-weight: 800; font-size: 16px; letter-spacing: -0.5px; }
        .container { padding: 20px 15px; max-width: 800px; margin: auto; }
        .user-header { text-align: center; margin-bottom: 30px; padding-bottom: 20px; border-bottom: 1px solid var(--border); }
        .user-avatar { width: 70px; height: 70px; background: linear-gradient(135deg, var(--blue), var(--accent)); border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 28px; font-weight: 900; margin: 0 auto 15px; box-shadow: 0 0 20px rgba(124,58,237,0.2); }
        .user-header h1 { font-size: 22px; font-weight: 900; margin: 0; }
        .user-header p { color: var(--text-muted); font-size: 13px; margin-top: 5px; }
        .srv-card { background: var(--card); border-radius: 20px; padding: 20px; border: 1px solid var(--border); margin-bottom: 20px; transition: 0.3s ease; }
        .srv-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; gap: 10px; }
        .srv-info { flex: 1; min-width: 0; }
        .srv-info h3 { margin: 0; font-size: 17px; font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .srv-path { margin-top: 6px; font-size: 11px; color: var(--text-muted); background: rgba(255,255,255,0.05); padding: 3px 8px; border-radius: 6px; display: inline-block; font-family: monospace; }
        .status-badge { flex-shrink: 0; padding: 6px 10px; border-radius: 12px; font-size: 10px; font-weight: 800; text-transform: uppercase; background: rgba(255,255,255,0.05); color: var(--text-muted); border: 1px solid var(--border); display: flex; align-items: center; gap: 5px; min-width: 85px; justify-content: center; }
        .status-dot { width: 7px; height: 7px; border-radius: 50%; background: #555; }
        .status-online { color: var(--success); background: rgba(50,215,75,0.1); border-color: rgba(50,215,75,0.2); }
        .status-online .status-dot { background: var(--success); box-shadow: 0 0 8px var(--success); animation: pulse 2s infinite; }
        .status-suspended { color: var(--danger); background: rgba(255,59,48,0.1); border-color: rgba(255,59,48,0.3); }
        .status-suspended .status-dot { background: var(--danger); }
        @keyframes pulse { 0% { opacity:1; } 50% { opacity:0.4; } 100% { opacity:1; } }
        .action-grid { display: grid; grid-template-columns: repeat(2,1fr); gap: 10px; }
        .btn { padding: 12px; border-radius: 12px; border: none; font-size: 12px; font-weight: 700; cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 6px; color: #fff; transition: 0.2s; }
        .btn-login { background: rgba(0,122,255,0.15); color: var(--blue); border: 1px solid rgba(0,122,255,0.1); }
        .btn-files { background: rgba(255,255,255,0.05); color: #fff; border: 1px solid var(--border); }
        .btn-suspend { background: rgba(255,159,10,0.15); color: var(--warning); border: 1px solid rgba(255,159,10,0.2); }
        .btn-unsuspend { background: rgba(50,215,75,0.15); color: var(--success); border: 1px solid rgba(50,215,75,0.2); }
        .btn-stop { background: rgba(255,59,48,0.1); color: var(--danger); border: 1px solid rgba(255,59,48,0.1); }
        .btn-game { background: rgba(124,58,237,0.15); color: var(--accent); border: 1px solid rgba(124,58,237,0.2); }
        .destroy-zone { margin-top: 15px; border-top: 1px solid var(--border); padding-top: 12px; text-align: center; }
        .btn-destroy { background: transparent; color: #444; font-size: 10px; font-weight: 700; cursor: pointer; border: none; }
        .btn-destroy:hover { color: var(--danger); }
        .empty-state { text-align: center; padding: 50px 0; color: var(--text-muted); }
        .expire-badge { font-size: 10px; padding: 2px 8px; border-radius: 10px; background: rgba(255,159,10,0.15); color: var(--warning); display: inline-block; margin-top: 4px; }
        .expired-badge { background: rgba(255,59,48,0.15); color: var(--danger); }
    </style>
</head>
<body>
<div class="topbar">
    <div class="back-btn" onclick="location.href='/admin/panel'"><i class="fas fa-arrow-left"></i></div>
    <div class="page-title">Manage User Servers</div>
    <div style="width:40px;"></div>
</div>
<div class="container">
    <div class="user-header animate__animated animate__fadeInDown">
        <div class="user-avatar">{{ user.fname[0] }}</div>
        <h1>{{ user.fname }}</h1>
        <p>{{ user.email }}</p>
        {% if user.is_premium %}
        <div style="margin-top:8px;display:flex;gap:10px;justify-content:center;">
            <span style="background:rgba(255,215,0,0.15);color:#ffd700;padding:4px 12px;border-radius:10px;font-size:12px;">👑 Premium</span>
            <span style="background:rgba(255,159,10,0.15);color:#ff9f0a;padding:4px 12px;border-radius:10px;font-size:12px;">Expires: {{ user.premium_expire }}</span>
        </div>
        {% endif %}
    </div>
    <div style="margin-bottom:20px;display:flex;gap:10px;flex-wrap:wrap;">
        <button class="btn btn-game" onclick="uploadGame()"><i class="fas fa-gamepad"></i> Upload Game</button>
        <button class="btn btn-login" onclick="location.href='/admin/login-as/{{ user.id }}'"><i class="fas fa-user-shield"></i> Login as User</button>
    </div>
    {% if servers %}
        {% for s in servers %}
        <div class="srv-card animate__animated animate__fadeInUp" id="card-{{ s.id }}">
            <div class="srv-header">
                <div class="srv-info">
                    <h3><i class="fas fa-server" style="color:var(--accent)"></i> {{ s.name }}</h3>
                    <div class="srv-path">{{ s.folder }}</div>
                    {% if s.expire_date %}
                    <div class="expire-badge {% if s.expire_date < now %}expired-badge{% endif %}">
                        <i class="fas fa-calendar"></i> Expires: {{ s.expire_date }}
                        {% if s.expire_date < now %} ⚠️ EXPIRED{% endif %}
                    </div>
                    {% endif %}
                </div>
                <div class="status-badge {% if s.status == 'suspended' %}status-suspended{% elif s.online %}status-online{% endif %}">
                    <span class="status-dot"></span>
                    <span class="text">{% if s.status == 'suspended' %}SUSPENDED{% elif s.online %}ONLINE{% else %}OFFLINE{% endif %}</span>
                </div>
            </div>
            <div class="action-grid">
                <button class="btn btn-login" onclick="location.href='/admin/login-as/{{ user.id }}'"><i class="fas fa-user-shield"></i> Access</button>
                <button class="btn btn-files" onclick="location.href='/admin/files/{{ s.folder }}'"><i class="fas fa-folder"></i> Files</button>
                {% if s.status == 'suspended' %}
                <button class="btn btn-unsuspend" onclick="toggleSuspension('{{ s.id }}', 'active')"><i class="fas fa-unlock"></i> Unsuspend</button>
                {% else %}
                <button class="btn btn-suspend" onclick="toggleSuspension('{{ s.id }}', 'suspended')"><i class="fas fa-ban"></i> Suspend</button>
                {% endif %}
                <button class="btn btn-stop" onclick="serverAction('{{ s.folder }}', 'stop')"><i class="fas fa-power-off"></i> Force Stop</button>
                <button class="btn btn-game" onclick="setExpireDate('{{ s.id }}')"><i class="fas fa-calendar"></i> Set Expire</button>
                <button class="btn btn-game" onclick="getGameDownload('{{ s.id }}')"><i class="fas fa-download"></i> Game Link</button>
            </div>
            <div class="destroy-zone">
                <button class="btn-destroy" onclick="deleteServer('{{ s.id }}', '{{ s.folder }}')"><i class="fas fa-trash-alt"></i> DESTROY INSTANCE</button>
            </div>
        </div>
        {% endfor %}
    {% else %}
        <div class="empty-state"><i class="fas fa-ghost" style="font-size:40px;margin-bottom:20px;"></i><p>No servers found for this user.</p></div>
    {% endif %}
</div>
<script>
async function serverAction(folder, act) {
    const res = await fetch(`/server/action/${folder}/${act}`, { method: 'POST' });
    const data = await res.json();
    if(data.status === 'started' || data.status === 'stopped' || data.status === 'ok') {
        Swal.fire({ toast: true, position: 'top', icon: 'success', title: 'Action Processed', showConfirmButton: false, timer: 1500, background: '#1c1c1e', color: '#fff' });
        setTimeout(() => location.reload(), 1500);
    } else if (data.msg) { Swal.fire('Error', data.msg, 'error'); }
}
async function toggleSuspension(srvId, newStatus) {
    const actionText = newStatus === 'suspended' ? 'Suspend' : 'Unsuspend';
    const confirm = await Swal.fire({
        title: actionText + ' Server?', text: newStatus === 'suspended' ? "The user won't be able to start this server." : "The user will be able to manage this server again.",
        icon: 'warning', showCancelButton: true, confirmButtonColor: newStatus === 'suspended' ? '#ff9f0a' : '#32d74b', background: '#121216', color: '#fff'
    });
    if (confirm.isConfirmed) {
        try {
            const res = await fetch(`/admin/suspend-server/${srvId}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: newStatus }) });
            const data = await res.json();
            if (data.status === 'success') {
                Swal.fire({ icon: 'success', title: 'Updated', toast: true, position: 'top', showConfirmButton: false, timer: 1000 });
                setTimeout(() => location.reload(), 1000);
            }
        } catch (e) { Swal.fire('Error', 'Request failed', 'error'); }
    }
}
async function deleteServer(id, folder) {
    const confirm = await Swal.fire({
        title: 'Are you sure?', text: "Permanent data wipe for folder: " + folder,
        icon: 'error', showCancelButton: true, confirmButtonColor: '#ff3b30', background: '#121216', color: '#fff'
    });
    if (confirm.isConfirmed) {
        const res = await fetch(`/admin/delete-server/${id}`, { method: 'POST' });
        const data = await res.json();
        if(data.status === 'deleted') { location.reload(); }
    }
}
async function uploadGame() {
    const serverId = prompt('Enter Server ID to upload game:');
    if(!serverId) return;
    const input = document.createElement('input');
    input.type = 'file';
    input.onchange = async () => {
        if(!input.files[0]) return;
        const fd = new FormData();
        fd.append('game_file', input.files[0]);
        const res = await fetch(`/upload/game/${serverId}`, { method: 'POST', body: fd });
        const data = await res.json();
        if(data.status === 'success') {
            Swal.fire('Success', 'Game uploaded! Download URL: ' + data.download_url, 'success');
        } else {
            Swal.fire('Error', data.msg, 'error');
        }
    };
    input.click();
}
async function getGameDownload(serverId) {
    const res = await fetch(`/admin/game/download/${serverId}`);
    const data = await res.json();
    if(data.status === 'success' && data.games.length > 0) {
        const links = data.games.map(g => `<div><a href="${g.download_url}" target="_blank">${g.game_name}</a></div>`).join('');
        Swal.fire({ title: 'Game Downloads', html: links, background: '#121216', color: '#fff' });
    } else {
        Swal.fire('No games', 'No game files found for this server', 'info');
    }
}
async function setExpireDate(serverId) {
    const { value: expire_date } = await Swal.fire({
        title: 'Set Expire Date', input: 'date', background: '#121216', color: '#fff',
        inputValidator: (value) => { if(!value) return 'Please select a date'; }
    });
    if(expire_date) {
        const res = await fetch(`/admin/server/expire/${serverId}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ expire_date }) });
        const data = await res.json();
        if(data.status === 'success') { Swal.fire('Updated', 'Expire date set to ' + expire_date, 'success'); location.reload(); }
    }
}
</script>
</body>
</html>
'''

# ===================================================================
# 🚀 المسارات الرئيسية
# ===================================================================

@app.route('/')
def home():
    db = get_db()
    settings = db.execute('SELECT popup_title, popup_msg, popup_img, show_popup FROM admin_settings WHERE id=1').fetchone()
    db.close()
    return render_template_string(HOME_PAGE, announcement=settings)

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email')
        pwd = request.form.get('password')
        db = get_db()
        user = db.execute('SELECT * FROM users WHERE email=? OR username=?', (email, email)).fetchone()
        db.close()
        if user and check_password_hash(user['password'], pwd):
            if user['status'] == 'banned':
                return jsonify({'status': 'banned', 'msg': 'Your account has been suspended!'}), 403
            session['user_id'] = user['id']
            session['role'] = user['role']
            log_activity(user['id'], 'login', 'User logged in')
            return jsonify({'status': 'success', 'url': url_for('dashboard')})
        else:
            ip = request.remote_addr
            attempts = session.get('login_attempts', 0) + 1
            session['login_attempts'] = attempts
            if attempts > 5:
                block_ip(ip, "Too many login attempts", 1)
            return jsonify({'status': 'error', 'msg': 'Invalid credentials!'}), 401
    return render_template_string(LOGIN_PAGE)

@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        if request.form.get('honeypot_field'):
            block_ip(request.remote_addr, "Honeypot triggered", 24)
            return jsonify({'status': 'error', 'msg': 'Suspicious activity detected'}), 403
        
        fname = request.form.get('fname')
        lname = request.form.get('lname')
        username = request.form.get('username')
        email = request.form.get('email')
        pwd = request.form.get('password')
        cpwd = request.form.get('confirm_password')
        
        if pwd != cpwd:
            return jsonify({'status': 'error', 'msg': 'Passwords do not match!'}), 400
        if len(pwd) < 8:
            return jsonify({'status': 'error', 'msg': 'Password must be at least 8 characters!'}), 400
        if not re.search(r'[A-Z]', pwd) or not re.search(r'[a-z]', pwd) or not re.search(r'[0-9]', pwd):
            return jsonify({'status': 'error', 'msg': 'Password must contain uppercase, lowercase and numbers!'}), 400
        
        db = get_db()
        existing = db.execute('SELECT id FROM users WHERE email=? OR username=?', (email, username)).fetchone()
        if existing:
            db.close()
            return jsonify({'status': 'error', 'msg': 'Email or Username already taken!'}), 400
        
        pfp = request.files.get('pfp')
        pfp_name = 'default.png'
        if pfp:
            pfp_name = secure_filename(pfp.filename)
            pfp.save(os.path.join(app.config['UPLOAD_FOLDER'], pfp_name))
        
        hashed = generate_password_hash(pwd)
        api_key = generate_api_key()
        trial_end = get_trial_end()
        
        db.execute('''INSERT INTO users 
            (fname, lname, username, email, password, pfp, server_limit, api_key, trial_end, email_verified)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            (fname, lname, username, email, hashed, pfp_name, 1, api_key, trial_end, 0))
        
        user_id = db.lastrowid
        db.commit()
        db.close()
        log_activity(user_id, 'signup', f'New user registered: {email}')
        return jsonify({'status': 'success', 'url': url_for('login'), 'msg': 'Account created! You have 7 days free trial.'})
    
    return render_template_string(SIGNUP_PAGE)

@app.route('/dashboard')
@login_required
def dashboard():
    user = get_user()
    db = get_db()
    servers = db.execute('SELECT * FROM servers WHERE user_id=?', (user['id'],)).fetchall()
    db.close()
    return render_template_string(DASHBOARD_PAGE, user=user, servers=servers)

@app.route('/admin/panel')
@admin_required
def admin_panel():
    return render_template_string(ADMIN_PANEL_PAGE)

@app.route('/admin/manage-user/<int:uid>')
@admin_required
def admin_manage_user(uid):
    db = get_db()
    user = db.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
    rows = db.execute('SELECT * FROM servers WHERE user_id=?', (uid,)).fetchall()
    db.close()
    servers = []
    now_date = datetime.datetime.now().strftime('%Y-%m-%d')
    for r in rows:
        f = r['folder']
        online = (f in running_procs and running_procs[f].poll() is None) or (r['pid'] and psutil.pid_exists(r['pid']))
        servers.append({
            'id': r['id'], 'name': r['name'], 'folder': f,
            'online': online, 'status': r['server_status'],
            'expire_date': r['expire_date']
        })
    return render_template_string(ADMIN_MANAGE_USER_PAGE, user=user, servers=servers, now=now_date)

# ===================================================================
# 🎮 مسارات الخوادم
# ===================================================================

@app.route('/servers')
@login_required
def list_servers():
    user = get_user()
    db = get_db()
    rows = db.execute('SELECT * FROM servers WHERE user_id=?', (user['id'],)).fetchall()
    db.close()
    srvs = []
    for r in rows:
        f, saved_pid = r['folder'], r['pid']
        online = False
        if saved_pid and psutil.pid_exists(saved_pid):
            try:
                p = psutil.Process(saved_pid)
                if p.is_running() and p.status() != psutil.STATUS_ZOMBIE:
                    online = True
            except:
                pass
        elif f in running_procs and running_procs[f].poll() is None:
            online = True
        
        expired = is_server_expired(r)
        
        uptime = get_precise_uptime(start_times.get(f)) if online and f in start_times else ("Online" if online else "Offline")
        cpu, ram = "0%", "0MB"
        if online:
            try:
                p_pid = running_procs[f].pid if f in running_procs else saved_pid
                process = psutil.Process(p_pid)
                cpu, ram = f"{process.cpu_percent(interval=None)}%", f"{process.memory_info().rss / (1024 * 1024):.1f}MB"
            except:
                pass
        srvs.append({
            'name': r['name'], 'folder': f, 'online': online, 
            'startup': r['startup'], 'uptime': uptime, 
            'cpu': cpu, 'ram': ram, 'status': r['server_status'],
            'game_type': r['game_type'], 'port': r['port'],
            'expire_date': r['expire_date'], 'expired': expired,
            'api_endpoint': r['api_endpoint']
        })
    return jsonify({'servers': srvs})

@app.route('/add', methods=['POST'])
@login_required
def add_srv():
    user = get_user()
    db = get_db()
    count = db.execute('SELECT COUNT(*) as count FROM servers WHERE user_id=?', (user['id'],)).fetchone()['count']
    if count >= user['server_limit']:
        db.close()
        return jsonify({'status': 'error', 'msg': f"Limit Reached! Max: {user['server_limit']}"})
    
    name = request.json.get('name')
    game_type = request.json.get('game_type')
    folder = secure_filename(name).lower() + "_" + str(int(time.time()))
    
    api_endpoint = generate_api_endpoint(folder, name)
    api_key = generate_api_key()
    
    port = None
    if game_type and game_type in GAME_TYPES:
        port = GAME_TYPES[game_type]['port']
        existing = db.execute('SELECT port FROM servers WHERE port=?', (port,)).fetchone()
        if existing:
            for i in range(1, 100):
                new_port = port + i
                existing = db.execute('SELECT port FROM servers WHERE port=?', (new_port,)).fetchone()
                if not existing:
                    port = new_port
                    break
    
    db.execute('''INSERT INTO servers 
        (user_id, name, folder, status, startup, game_type, port, api_endpoint, api_key) 
        VALUES (?,?,?,?,?,?,?,?,?)''',
        (user['id'], name, folder, 'Offline', 'main.py', game_type, port, api_endpoint, api_key))
    db.commit()
    db.close()
    
    os.makedirs(os.path.join(app.config['BASE_STORAGE'], folder), exist_ok=True)
    return jsonify({'status': 'success', 'api_endpoint': api_endpoint})

@app.route('/server/action/<folder>/<act>', methods=['POST'])
@login_required
def server_action(folder, act):
    db = get_db()
    srv_data = db.execute('SELECT server_status, expire_date FROM servers WHERE folder=?', (folder,)).fetchone()
    if srv_data and srv_data['server_status'] == 'suspended':
        db.close()
        return jsonify({'status': 'error', 'msg': 'This server is suspended by Admin.'})
    
    if is_server_expired(srv_data):
        db.close()
        return jsonify({'status': 'error', 'msg': 'Server has expired. Please renew.'})

    path = os.path.join(app.config['BASE_STORAGE'], folder)
    log_file_path = os.path.join(path, 'console.log')
    now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    
    if act == 'install':
        req_path = os.path.join(path, 'requirements.txt')
        if os.path.exists(req_path):
            f_log = open(log_file_path, 'a')
            f_log.write(f"\n[{now}] 📦 Package Installation Started...\n")
            f_log.flush()
            subprocess.Popen(['pip', 'install', '-r', 'requirements.txt'], cwd=path, stdout=f_log, stderr=f_log)
            db.close()
            return jsonify({'status': 'installing'})
        db.close()
        return jsonify({'status': 'error', 'msg': 'requirements.txt missing'})

    if act in ['start', 'restart']:
        row = db.execute('SELECT pid FROM servers WHERE folder=?', (folder,)).fetchone()
        old_pid = row['pid'] if row else None
        if folder in running_procs or (old_pid and psutil.pid_exists(old_pid)):
            try: 
                t_pid = running_procs[folder].pid if folder in running_procs else old_pid
                os.killpg(os.getpgid(t_pid), signal.SIGKILL)
            except: pass
        srv = db.execute('SELECT startup FROM servers WHERE folder=?', (folder,)).fetchone()
        startup_file = srv['startup'] if srv and srv['startup'] else 'main.py'
        f_log = open(log_file_path, 'a')
        f_log.write(f"\n[{now}] 🚀 Instance {act.upper()}ED Successfully\n")
        proc = subprocess.Popen(['python3', startup_file], cwd=path, stdout=f_log, stderr=f_log, preexec_fn=os.setsid)
        running_procs[folder], start_times[folder] = proc, time.time()
        db.execute('UPDATE servers SET pid=? WHERE folder=?', (proc.pid, folder))
        db.commit()
        db.close()
        return jsonify({'status': 'started'})
    elif act == 'stop':
        row = db.execute('SELECT pid FROM servers WHERE folder=?', (folder,)).fetchone()
        t_pid = running_procs[folder].pid if folder in running_procs else (row['pid'] if row else None)
        if t_pid:
            try: os.killpg(os.getpgid(t_pid), signal.SIGKILL)
            except: pass
        if folder in running_procs: del running_procs[folder]
        db.execute('UPDATE servers SET pid=NULL WHERE folder=?', (folder,))
        db.commit()
        db.close()
        with open(log_file_path, 'a') as f: f.write(f"\n[{now}] 🛑 Instance STOPPED\n")
        return jsonify({'status': 'stopped'})
    db.close()
    return jsonify({'status': 'ok'})

@app.route('/server/log/<folder>')
@login_required
def server_log(folder):
    path = os.path.join(app.config['BASE_STORAGE'], folder, 'console.log')
    if os.path.exists(path):
        with open(path, 'r') as f:
            content = f.read()[-5000:]
        online = False
        if folder in running_procs and running_procs[folder].poll() is None:
            online = True
        else:
            db = get_db()
            srv = db.execute('SELECT pid FROM servers WHERE folder=?', (folder,)).fetchone()
            db.close()
            if srv and srv['pid'] and psutil.pid_exists(srv['pid']):
                online = True
        uptime = get_precise_uptime(start_times.get(folder)) if online and folder in start_times else ("Online" if online else "Offline")
        return jsonify({'log': content, 'online': online, 'uptime': uptime})
    return jsonify({'log': 'Waiting for logs...', 'online': False, 'uptime': 'Offline'})

@app.route('/server/set-startup/<folder>', methods=['POST'])
@login_required
def set_startup(folder):
    cmd = request.json.get('file')
    db = get_db()
    db.execute('UPDATE servers SET startup=? WHERE folder=?', (cmd, folder))
    db.commit()
    db.close()
    return jsonify({'status': 'success'})

@app.route('/server/delete/<folder>', methods=['POST'])
@login_required
def delete_server(folder):
    db = get_db()
    srv_data = db.execute('SELECT server_status, pid FROM servers WHERE folder=?', (folder,)).fetchone()
    if srv_data and srv_data['server_status'] == 'suspended':
        db.close()
        return jsonify({'status': 'error', 'msg': 'Suspended servers cannot be deleted!'})
    t_pid = running_procs[folder].pid if folder in running_procs else (srv_data['pid'] if srv_data else None)
    if t_pid:
        try: os.killpg(os.getpgid(t_pid), signal.SIGKILL)
        except: pass
    if folder in running_procs: del running_procs[folder]
    db.execute('DELETE FROM servers WHERE folder=?', (folder,))
    db.commit()
    db.close()
    path = os.path.join(app.config['BASE_STORAGE'], folder)
    if os.path.exists(path): shutil.rmtree(path)
    return jsonify({'status': 'deleted'})

# ===================================================================
# 📁 مسارات الملفات
# ===================================================================

@app.route('/files/list/<folder>')
@login_required
def flist(folder):
    sub_path = request.args.get('path', '')
    full_path = os.path.normpath(os.path.join(app.config['BASE_STORAGE'], folder, sub_path))
    if not full_path.startswith(app.config['BASE_STORAGE']):
        return jsonify([])
    if not os.path.exists(full_path):
        return jsonify([])
    items = []
    for f in sorted(os.listdir(full_path)):
        if f == 'console.log':
            continue
        p = os.path.join(full_path, f)
        is_zip = f.lower().endswith('.zip')
        items.append({
            'name': f, 'is_dir': os.path.isdir(p), 'is_zip': is_zip,
            'rel_path': os.path.join(sub_path, f),
            'size': os.path.getsize(p) if os.path.isfile(p) else 0,
            'modified': datetime.datetime.fromtimestamp(os.path.getmtime(p)).strftime('%Y-%m-%d %H:%M')
        })
    return jsonify(items)

@app.route('/files/upload/<folder>', methods=['POST'])
@login_required
def fupload(folder):
    sub_path = request.form.get('path', '')
    file = request.files.get('file')
    if not file:
        return jsonify({'status': 'error', 'msg': 'No file provided'})
    dest = os.path.join(app.config['BASE_STORAGE'], folder, sub_path)
    if not os.path.exists(dest):
        os.makedirs(dest)
    file.save(os.path.join(dest, secure_filename(file.filename)))
    return jsonify({'status': 'success'})

@app.route('/files/delete-bulk/<folder>', methods=['POST'])
@login_required
def fdelete_bulk(folder):
    data = request.json
    sub_path = data.get('path', '')
    names = data.get('names', [])
    base = os.path.join(app.config['BASE_STORAGE'], folder, sub_path)
    if not names:
        names = [f for f in os.listdir(base) if f != 'console.log']
    for name in names:
        p = os.path.join(base, name)
        if name == 'console.log':
            continue
        try:
            if os.path.isdir(p):
                shutil.rmtree(p)
            elif os.path.exists(p):
                os.remove(p)
        except:
            pass
    return jsonify({'status': 'ok'})

@app.route('/files/create-folder/<folder>', methods=['POST'])
@login_required
def fcreate_folder(folder):
    data = request.json
    name = data.get('name')
    sub_path = data.get('path', '')
    p = os.path.join(app.config['BASE_STORAGE'], folder, sub_path, secure_filename(name))
    os.makedirs(p, exist_ok=True)
    return jsonify({'status': 'success'})

# ===================================================================
# 👑 المسارات الإدارية
# ===================================================================

@app.route('/admin/stats')
@admin_required
def admin_stats():
    db = get_db()
    users = db.execute('SELECT * FROM users').fetchall()
    user_list = []
    for u in users:
        srvs = db.execute('SELECT * FROM servers WHERE user_id=?', (u['id'],)).fetchall()
        active_srvs = 0
        for s in srvs:
            is_on = False
            if s['pid'] and psutil.pid_exists(s['pid']):
                try:
                    proc = psutil.Process(s['pid'])
                    if proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE:
                        is_on = True
                except:
                    pass
            elif s['folder'] in running_procs and running_procs[s['folder']].poll() is None:
                is_on = True
            if is_on:
                active_srvs += 1
        user_list.append({
            'id': u['id'], 'fname': u['fname'], 'email': u['email'],
            'srv_count': len(srvs), 'active_srvs': active_srvs,
            'status': u['status'], 'role': u['role'], 'server_limit': u['server_limit'],
            'is_premium': u['is_premium'], 'premium_expire': u['premium_expire']
        })
    db.close()
    total_cpu = psutil.cpu_percent()
    total_ram = psutil.virtual_memory().percent
    return jsonify({'users': user_list, 'sys_cpu': f"{total_cpu}%", 'sys_ram': f"{total_ram}%"})

@app.route('/admin/user/update', methods=['POST'])
@admin_required
def admin_update_user():
    data = request.json
    db = get_db()
    db.execute('UPDATE users SET role=?, status=?, server_limit=? WHERE id=?',
               (data['role'], data['status'], data['limit'], data['user_id']))
    db.commit()
    db.close()
    return jsonify({'status': 'success'})

@app.route('/admin/create-user', methods=['POST'])
@admin_required
def admin_create_user():
    data = request.json
    db = get_db()
    hashed = generate_password_hash(data['pass'])
    api_key = generate_api_key()
    trial_end = get_trial_end()
    db.execute('INSERT INTO users (fname, email, password, server_limit, api_key, trial_end) VALUES (?,?,?,?,?,?)',
               (data['name'], data['email'], hashed, data['limit'], api_key, trial_end))
    db.commit()
    db.close()
    return jsonify({'status': 'success'})

@app.route('/admin/delete-user/<int:uid>', methods=['POST'])
@admin_required
def admin_delete_user(uid):
    db = get_db()
    srvs = db.execute('SELECT folder FROM servers WHERE user_id=?', (uid,)).fetchall()
    for s in srvs:
        path = os.path.join(app.config['BASE_STORAGE'], s['folder'])
        if os.path.exists(path):
            shutil.rmtree(path)
    db.execute('DELETE FROM servers WHERE user_id=?', (uid,))
    db.execute('DELETE FROM users WHERE id=?', (uid,))
    db.commit()
    db.close()
    return jsonify({'status': 'deleted'})

@app.route('/admin/login-as/<int:uid>')
@admin_required
def admin_login_as(uid):
    session['user_id'] = uid
    return redirect(url_for('dashboard'))

@app.route('/admin/suspend-server/<int:sid>', methods=['POST'])
@admin_required
def admin_suspend_server(sid):
    status = request.json.get('status')
    db = get_db()
    db.execute('UPDATE servers SET server_status=? WHERE id=?', (status, sid))
    db.commit()
    db.close()
    return jsonify({'status': 'success'})

@app.route('/admin/delete-server/<int:sid>', methods=['POST'])
@admin_required
def admin_delete_server_by_id(sid):
    db = get_db()
    srv = db.execute('SELECT folder FROM servers WHERE id=?', (sid,)).fetchone()
    if srv:
        folder = srv['folder']
        if folder in running_procs:
            try:
                os.killpg(os.getpgid(running_procs[folder].pid), signal.SIGKILL)
            except:
                pass
            del running_procs[folder]
        db.execute('DELETE FROM servers WHERE id=?', (sid,))
        db.commit()
        path = os.path.join(app.config['BASE_STORAGE'], folder)
        if os.path.exists(path):
            shutil.rmtree(path)
        db.close()
        return jsonify({'status': 'deleted'})
    db.close()
    return jsonify({'status': 'error', 'msg': 'Server not found'})

# ===================================================================
# 🔌 مسارات API
# ===================================================================

@app.route('/api/login', methods=['POST'])
def api_login():
    data = request.json
    email = data.get('email')
    pwd = data.get('password')
    db = get_db()
    user = db.execute('SELECT * FROM users WHERE email=? OR username=?', (email, email)).fetchone()
    db.close()
    if user and check_password_hash(user['password'], pwd):
        if user['status'] == 'banned':
            return jsonify({'status': 'error', 'msg': 'Account banned'}), 403
        return jsonify({'status': 'success', 'api_key': user['api_key'], 'user': {'id': user['id'], 'username': user['username'], 'email': user['email']}})
    return jsonify({'status': 'error', 'msg': 'Invalid credentials'}), 401

@app.route('/api/servers', methods=['GET'])
def api_servers():
    api_key = request.headers.get('X-API-Key')
    if not api_key:
        return jsonify({'status': 'error', 'msg': 'API key required'}), 401
    db = get_db()
    user = db.execute('SELECT * FROM users WHERE api_key=?', (api_key,)).fetchone()
    db.close()
    if not user:
        return jsonify({'status': 'error', 'msg': 'Invalid API key'}), 401
    db = get_db()
    rows = db.execute('SELECT * FROM servers WHERE user_id=?', (user['id'],)).fetchall()
    db.close()
    return jsonify({'status': 'success', 'servers': [dict(r) for r in rows]})

# ===================================================================
# 📊 مسارات الإحصائيات
# ===================================================================

@app.route('/stats')
@login_required
def stats():
    return jsonify({'cpu': psutil.cpu_percent(), 'ram': psutil.virtual_memory().percent, 'storage': psutil.disk_usage('/').percent, 'network': 0})

# ===================================================================
# ⚠️ معالجة الأخطاء
# ===================================================================

@app.errorhandler(404)
def not_found(error):
    return jsonify({'error': 'Not found'}), 404

@app.errorhandler(403)
def forbidden(error):
    return jsonify({'error': 'Access denied'}), 403

@app.errorhandler(413)
def too_large(error):
    return jsonify({'error': 'File too large'}), 413

@app.errorhandler(500)
def server_error(error):
    logger.error(f"Server error: {error}")
    return jsonify({'error': 'Internal server error'}), 500

# ===================================================================
# 🚀 تشغيل التطبيق
# ===================================================================

if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', port=8080, debug=True)