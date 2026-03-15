from flask import Flask, render_template, request, jsonify, send_from_directory
import sqlite3
import os
from datetime import date, timedelta

app = Flask(__name__)
# Use /data/tracker.db on Railway (persistent volume), local otherwise
DB_PATH = os.path.join(os.environ.get('RAILWAY_VOLUME_MOUNT_PATH', ''), 'tracker.db') \
    if os.environ.get('RAILWAY_VOLUME_MOUNT_PATH') else 'tracker.db'



def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_db()
    conn.execute('''CREATE TABLE IF NOT EXISTS workouts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            name TEXT NOT NULL,
            notes TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS exercises (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workout_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            is_cardio INTEGER DEFAULT 0,
            sets INTEGER,
            reps INTEGER,
            weight REAL,
            weight_unit TEXT DEFAULT 'kg',
            duration_mins REAL,
            distance REAL,
            distance_unit TEXT DEFAULT 'km'
        )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS ai_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            topic TEXT NOT NULL,
            duration_mins INTEGER NOT NULL,
            resource_type TEXT DEFAULT 'Other',
            resource_name TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS body_weight (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    weight REAL NOT NULL,
    unit TEXT DEFAULT 'kg',
    notes TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL UNIQUE,
    target INTEGER NOT NULL
)''')
    conn.execute("INSERT OR IGNORE INTO goals (type, target) VALUES ('workouts_per_week', 4)")
    conn.execute("INSERT OR IGNORE INTO goals (type, target) VALUES ('ai_hours_per_week', 5)")
    conn.commit()
    conn.close()


def calculate_streak(table):
    conn = get_db()
    rows = conn.execute(f'SELECT DISTINCT date FROM {table} ORDER BY date DESC').fetchall()
    conn.close()
    if not rows:
        return 0
    dates = {r['date'] for r in rows}
    today = date.today()
    start = today if today.isoformat() in dates else today - timedelta(days=1)
    if start.isoformat() not in dates:
        return 0
    streak = 0
    check = start
    while check.isoformat() in dates:
        streak += 1
        check -= timedelta(days=1)
    return streak


@app.route('/')
def dashboard():
    conn = get_db()
    today = date.today().isoformat()
    week_ago = (date.today() - timedelta(days=6)).isoformat()

    today_workouts = conn.execute(
        'SELECT COUNT(*) as c FROM workouts WHERE date=?', (today,)
    ).fetchone()['c']

    today_ai_mins = conn.execute(
        'SELECT COALESCE(SUM(duration_mins),0) as t FROM ai_sessions WHERE date=?', (today,)
    ).fetchone()['t']

    total_workouts = conn.execute('SELECT COUNT(*) as c FROM workouts').fetchone()['c']
    total_ai_hours = conn.execute(
        'SELECT COALESCE(SUM(duration_mins),0) as t FROM ai_sessions'
    ).fetchone()['t'] / 60

    weekly_workouts = conn.execute(
        'SELECT date, COUNT(*) as count FROM workouts WHERE date>=? GROUP BY date ORDER BY date',
        (week_ago,)
    ).fetchall()

    weekly_ai = conn.execute(
        'SELECT date, SUM(duration_mins) as total FROM ai_sessions WHERE date>=? GROUP BY date ORDER BY date',
        (week_ago,)
    ).fetchall()

    recent_workouts = conn.execute(
        'SELECT * FROM workouts ORDER BY date DESC, created_at DESC LIMIT 4'
    ).fetchall()

    recent_ai = conn.execute(
        'SELECT * FROM ai_sessions ORDER BY date DESC, created_at DESC LIMIT 4'
    ).fetchall()

    # Goals progress this week
    goals_row = conn.execute('SELECT type, target FROM goals').fetchall()
    goals = {g['type']: g['target'] for g in goals_row}
    week_start = (date.today() - timedelta(days=date.today().weekday())).isoformat()
    week_workouts_count = conn.execute(
        'SELECT COUNT(*) as c FROM workouts WHERE date >= ?', (week_start,)
    ).fetchone()['c']
    week_ai_mins_count = conn.execute(
        'SELECT COALESCE(SUM(duration_mins),0) as t FROM ai_sessions WHERE date >= ?', (week_start,)
    ).fetchone()['t']

    conn.close()

    return render_template('dashboard.html',
        workout_streak=calculate_streak('workouts'),
        ai_streak=calculate_streak('ai_sessions'),
        today_workouts=today_workouts,
        today_ai_mins=int(today_ai_mins),
        total_workouts=total_workouts,
        total_ai_hours=round(total_ai_hours, 1),
        weekly_workouts=[dict(r) for r in weekly_workouts],
        weekly_ai=[dict(r) for r in weekly_ai],
        recent_workouts=[dict(r) for r in recent_workouts],
        recent_ai=[dict(r) for r in recent_ai],
        today=today,
        goals=goals,
        week_workouts_count=week_workouts_count,
        week_ai_hours_count=round(week_ai_mins_count/60, 1),
    )


@app.route('/workout')
def workout():
    conn = get_db()
    workouts_raw = conn.execute(
        'SELECT * FROM workouts ORDER BY date DESC, created_at DESC'
    ).fetchall()
    workouts = []
    for w in workouts_raw:
        exs = conn.execute('SELECT * FROM exercises WHERE workout_id=?', (w['id'],)).fetchall()
        workouts.append({**dict(w), 'exercises': [dict(e) for e in exs]})
    conn.close()
    return render_template('workout.html', workouts=workouts, today=date.today().isoformat())


@app.route('/workout/add', methods=['POST'])
def add_workout():
    data = request.json
    conn = get_db()
    cur = conn.execute(
        'INSERT INTO workouts (date, name, notes) VALUES (?,?,?)',
        (data['date'], data['name'], data.get('notes', ''))
    )
    wid = cur.lastrowid
    for ex in data.get('exercises', []):
        if ex.get('is_cardio'):
            conn.execute(
                'INSERT INTO exercises (workout_id,name,is_cardio,duration_mins,distance,distance_unit) VALUES (?,?,1,?,?,?)',
                (wid, ex['name'], ex.get('duration_mins'), ex.get('distance'), ex.get('distance_unit', 'km'))
            )
        else:
            conn.execute(
                'INSERT INTO exercises (workout_id,name,sets,reps,weight,weight_unit) VALUES (?,?,?,?,?,?)',
                (wid, ex['name'], ex.get('sets'), ex.get('reps'), ex.get('weight'), ex.get('weight_unit', 'kg'))
            )
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'id': wid})


@app.route('/workout/delete/<int:wid>', methods=['DELETE'])
def delete_workout(wid):
    conn = get_db()
    conn.execute('DELETE FROM workouts WHERE id=?', (wid,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})


@app.route('/ai-learning')
def ai_learning():
    conn = get_db()
    sessions = conn.execute(
        'SELECT * FROM ai_sessions ORDER BY date DESC, created_at DESC'
    ).fetchall()
    topics = conn.execute(
        'SELECT topic, SUM(duration_mins) as total, COUNT(*) as count FROM ai_sessions GROUP BY topic ORDER BY total DESC'
    ).fetchall()
    total_mins = conn.execute('SELECT COALESCE(SUM(duration_mins),0) as t FROM ai_sessions').fetchone()['t']
    conn.close()
    return render_template('ai_learning.html',
        sessions=[dict(s) for s in sessions],
        topics=[dict(t) for t in topics],
        total_hours=round(total_mins / 60, 1),
        today=date.today().isoformat()
    )


@app.route('/ai-learning/add', methods=['POST'])
def add_ai_session():
    data = request.json
    conn = get_db()
    cur = conn.execute(
        'INSERT INTO ai_sessions (date,topic,duration_mins,resource_type,resource_name,notes) VALUES (?,?,?,?,?,?)',
        (data['date'], data['topic'], data['duration_mins'],
         data.get('resource_type', 'Other'), data.get('resource_name', ''), data.get('notes', ''))
    )
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'id': cur.lastrowid})


@app.route('/ai-learning/delete/<int:sid>', methods=['DELETE'])
def delete_ai_session(sid):
    conn = get_db()
    conn.execute('DELETE FROM ai_sessions WHERE id=?', (sid,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})


@app.route('/snapshot')
def snapshot():
    conn = get_db()
    today = date.today()
    week_start = (today - timedelta(days=today.weekday())).isoformat()
    week_end = today.isoformat()
    month_start = today.replace(day=1).isoformat()

    week_workouts = conn.execute(
        'SELECT COUNT(*) as c FROM workouts WHERE date >= ? AND date <= ?', (week_start, week_end)
    ).fetchone()['c']

    week_ai_mins = conn.execute(
        'SELECT COALESCE(SUM(duration_mins),0) as t FROM ai_sessions WHERE date >= ? AND date <= ?', (week_start, week_end)
    ).fetchone()['t']

    month_workouts = conn.execute(
        'SELECT COUNT(*) as c FROM workouts WHERE date >= ?', (month_start,)
    ).fetchone()['c']

    month_ai_hours = conn.execute(
        'SELECT COALESCE(SUM(duration_mins),0) as t FROM ai_sessions WHERE date >= ?', (month_start,)
    ).fetchone()['t'] / 60

    top_topics = conn.execute(
        '''SELECT topic, SUM(duration_mins) as total FROM ai_sessions
           WHERE date >= ? GROUP BY topic ORDER BY total DESC LIMIT 4''',
        (month_start,)
    ).fetchall()

    total_workouts = conn.execute('SELECT COUNT(*) as c FROM workouts').fetchone()['c']
    total_ai_hours = conn.execute('SELECT COALESCE(SUM(duration_mins),0) as t FROM ai_sessions').fetchone()['t'] / 60

    prs = conn.execute(
        '''SELECT e.name, MAX(e.weight) as best_weight, e.weight_unit, MAX(e.reps) as best_reps
           FROM exercises e WHERE e.is_cardio=0 AND e.weight IS NOT NULL
           GROUP BY e.name ORDER BY best_weight DESC LIMIT 5'''
    ).fetchall()

    conn.close()
    return render_template('snapshot.html',
        week_workouts=week_workouts,
        week_ai_hours=round(week_ai_mins / 60, 1),
        month_workouts=month_workouts,
        month_ai_hours=round(month_ai_hours, 1),
        top_topics=[dict(t) for t in top_topics],
        total_workouts=total_workouts,
        total_ai_hours=round(total_ai_hours, 1),
        prs=[dict(p) for p in prs],
        workout_streak=calculate_streak('workouts'),
        ai_streak=calculate_streak('ai_sessions'),
        week_label=f"Week of {(today - timedelta(days=today.weekday())).strftime('%b %d, %Y')}",
        month_label=today.strftime('%B %Y'),
        today=today.isoformat()
    )


@app.route('/weight')
def weight():
    conn = get_db()
    entries = conn.execute('SELECT * FROM body_weight ORDER BY date DESC').fetchall()
    conn.close()
    return render_template('weight.html',
        entries=[dict(e) for e in entries],
        today=date.today().isoformat()
    )


@app.route('/weight/add', methods=['POST'])
def add_weight():
    data = request.json
    conn = get_db()
    cur = conn.execute(
        'INSERT INTO body_weight (date, weight, unit, notes) VALUES (?,?,?,?)',
        (data['date'], data['weight'], data.get('unit', 'kg'), data.get('notes', ''))
    )
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'id': cur.lastrowid})


@app.route('/weight/delete/<int:wid>', methods=['DELETE'])
def delete_weight(wid):
    conn = get_db()
    conn.execute('DELETE FROM body_weight WHERE id=?', (wid,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})


@app.route('/api/heatmap')
def heatmap_data():
    conn = get_db()
    days_back = 84
    start = (date.today() - timedelta(days=days_back)).isoformat()

    workouts = conn.execute(
        'SELECT date, COUNT(*) as count FROM workouts WHERE date >= ? GROUP BY date', (start,)
    ).fetchall()

    ai = conn.execute(
        'SELECT date, SUM(duration_mins) as total FROM ai_sessions WHERE date >= ? GROUP BY date', (start,)
    ).fetchall()

    conn.close()
    return jsonify({
        'workouts': {r['date']: r['count'] for r in workouts},
        'ai': {r['date']: r['total'] for r in ai}
    })


@app.route('/api/goals', methods=['GET'])
def get_goals():
    conn = get_db()
    goals = conn.execute('SELECT type, target FROM goals').fetchall()
    conn.close()
    return jsonify({g['type']: g['target'] for g in goals})


@app.route('/api/goals', methods=['POST'])
def update_goals():
    data = request.json
    conn = get_db()
    for gtype, target in data.items():
        conn.execute('UPDATE goals SET target=? WHERE type=?', (target, gtype))
    conn.commit()
    conn.close()
    return jsonify({'success': True})


@app.route('/sw.js')
def service_worker():
    return send_from_directory('static', 'sw.js', mimetype='application/javascript')


# Always initialize DB — works with gunicorn and direct python
init_db()

if __name__ == '__main__':
    print("\nTracker running -> http://localhost:5000\n")
    app.run(host='0.0.0.0', debug=True)
