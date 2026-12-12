from flask import (
    Flask, request, redirect, url_for,
    render_template, abort, Response, jsonify
)
import sqlite3
from pathlib import Path
import csv
import io

app = Flask(__name__)
DB = Path(__file__).with_name('words.db')
STATUS = {0: '未習得', 1: '曖昧', 2: '習得'}

POS = {
    'noun': '名詞',
    'verb': '動詞',
    'adjective': '形容詞',
    'adverb': '副詞',
    'pronoun': '代名詞',
    'preposition': '前置詞',
    'conjunction': '接続詞',
    'interjection': '間投詞',
    'determiner': '限定詞',
    'phrase': '熟語・フレーズ'
}


def normalize_pos(values):
    values = {v.strip().lower() for v in values}
    return ','.join(k for k in POS if k in values)


def connect():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    return conn


def init_db():
    with connect() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS words (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            word TEXT NOT NULL,
            meaning TEXT NOT NULL,
            example TEXT NOT NULL DEFAULT '',
            phonetic TEXT NOT NULL DEFAULT '',
            sentence TEXT NOT NULL DEFAULT '',
            part_of_speech TEXT NOT NULL DEFAULT '',
            status INTEGER NOT NULL DEFAULT 0
                CHECK(status IN (0,1,2))
        )''')

        columns = {
            row['name']
            for row in conn.execute(
                'PRAGMA table_info(words)'
            )
        }

        # 既存DBへの品詞カラム追加
        if 'part_of_speech' not in columns:
            conn.execute('''
                ALTER TABLE words
                ADD COLUMN part_of_speech TEXT NOT NULL DEFAULT ''
            ''')

        # 既存DBへの発音記号カラム追加
        if 'phonetic' not in columns:
            conn.execute('''
                ALTER TABLE words
                ADD COLUMN phonetic TEXT NOT NULL DEFAULT ''
            ''')

        # 既存DBへの例文カラム追加
        if 'sentence' not in columns:
            conn.execute('''
                ALTER TABLE words
                ADD COLUMN sentence TEXT NOT NULL DEFAULT ''
            ''')

        conn.execute('''CREATE TABLE IF NOT EXISTS lists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE
        )''')

        conn.execute('''CREATE TABLE IF NOT EXISTS word_lists (
            word_id INTEGER NOT NULL,
            list_id INTEGER NOT NULL,
            PRIMARY KEY (word_id, list_id),
            FOREIGN KEY (word_id)
                REFERENCES words(id) ON DELETE CASCADE,
            FOREIGN KEY (list_id)
                REFERENCES lists(id) ON DELETE CASCADE
        )''')


def back(**kwargs):
    page = request.form.get('page', 1, type=int)

    return redirect(url_for(
        'index',
        q=request.form.get('q', ''),
        status=request.form.get('filter', 'all'),
        list_id=request.form.get('list_filter', 'all'),
        pos=request.form.get('pos_filter', 'all'),
        page=page,
        **kwargs
    ))


DEFAULTS = {'theme': 'system', 'sort': 'abc', 'status': 'all', 'per_page': '100'}
OPTIONS = {'theme': ('system', 'light', 'dark'), 'sort': ('abc', 'new', 'old'),
           'status': ('all', '0', '1', '2'), 'per_page': ('50', '100', '300')}
ORDER = {'abc': 'word COLLATE NOCASE, id', 'new': 'id DESC', 'old': 'id ASC'}


def preferences():
    return {k: v if (v := request.cookies.get('ew_' + k)) in OPTIONS[k] else default
            for k, default in DEFAULTS.items()}


@app.get('/settings')
def settings():
    return render_template('settings.html', prefs=preferences(), statuses=STATUS)


@app.post('/settings')
def save_settings():
    reset = request.form.get('reset') == '1'
    response = redirect(url_for('index'))
    for k, default in DEFAULTS.items():
        value = default if reset else request.form.get(k, default)
        if value not in OPTIONS[k]:
            value = default
        response.set_cookie('ew_' + k, value, max_age=31536000,
                            httponly=True, samesite='Lax', secure=request.is_secure)
    return response


@app.get('/')
def index():
    q = request.args.get('q', '').strip()
    prefs = preferences()
    status = request.args.get('status', prefs['status'])
    list_id = request.args.get('list_id', 'all')
    pos = request.args.get('pos', 'all')

    page = max(1, request.args.get('page', 1, type=int))
    per_page = int(prefs['per_page'])

    where = '''
        FROM words
        WHERE (word LIKE ? OR meaning LIKE ?)
    '''

    params = [f'%{q}%', f'%{q}%']

    if status in ('0', '1', '2'):
        where += ' AND status = ?'
        params.append(int(status))
    else:
        status = 'all'

    if list_id.isdigit():
        where += ''' AND id IN (
            SELECT word_id FROM word_lists
            WHERE list_id = ?
        )'''
        params.append(int(list_id))
    else:
        list_id = 'all'

    # 品詞による絞り込み
    if pos in POS:
        where += " AND instr(',' || part_of_speech || ',', ?) > 0"
        params.append(',' + pos + ',')

    elif pos == 'unset':
        where += " AND part_of_speech = ''"

    else:
        pos = 'all'

    with connect() as conn:

        filtered_total = conn.execute(
            'SELECT COUNT(*) ' + where,
            params
        ).fetchone()[0]

        total_pages = max(
            1,
            (filtered_total + per_page - 1) // per_page
        )

        page = min(page, total_pages)
        offset = (page - 1) * per_page

        words = conn.execute(
            'SELECT * ' + where +
            ' ORDER BY ' + ORDER[prefs['sort']] +
            ' LIMIT ? OFFSET ?',
            (*params, per_page, offset)
        ).fetchall()

        counts = dict(conn.execute(
            'SELECT status, COUNT(*) FROM words GROUP BY status'
        ).fetchall())

        lists = conn.execute(
            'SELECT * FROM lists ORDER BY name'
        ).fetchall()

        memberships = {}

        if words:
            word_ids = [w['id'] for w in words]

            placeholders = ','.join(
                '?' for _ in word_ids
            )

            relations = conn.execute(
                f'''
                SELECT * FROM word_lists
                WHERE word_id IN ({placeholders})
                ''',
                word_ids
            ).fetchall()

            for row in relations:
                memberships.setdefault(
                    row['word_id'], []
                ).append(row['list_id'])

    return render_template(
        'index.html',
        words=words,
        counts=counts,
        statuses=STATUS,
        pos_options=POS,
        selected_pos=pos,
        q=q,
        selected=status,
        lists=lists,
        selected_list=list_id,
        memberships=memberships,
        csv_result=request.args.get('csv_result', ''),
        page=page,
        per_page=per_page,
        total_pages=total_pages,
        filtered_total=filtered_total,
        prefs=prefs
    )


def fields():
    word = request.form.get('word', '').strip()
    meaning = request.form.get('meaning', '').strip()
    example = request.form.get('example', '').strip()
    phonetic = request.form.get('phonetic', '').strip()
    sentence = request.form.get('sentence', '').strip()

    part_of_speech = normalize_pos(
        request.form.getlist('part_of_speech')
    )

    if not word or not meaning:
        abort(400, '単語と意味を入力してください。')

    return (
        word,
        meaning,
        example,
        phonetic,
        sentence,
        part_of_speech
    )


def save_word_lists(conn, word_id):
    list_ids = request.form.getlist(
        'list_ids', type=int
    )

    conn.execute(
        'DELETE FROM word_lists WHERE word_id=?',
        (word_id,)
    )

    for list_id in set(list_ids):
        conn.execute('''
            INSERT INTO word_lists(word_id, list_id)
            SELECT ?, id FROM lists WHERE id=?
        ''', (word_id, list_id))


def word_exists(conn, word, exclude_id=None):
    key = word.strip().casefold()

    return any(
        row['word'].strip().casefold() == key
        for row in conn.execute(
            'SELECT id, word FROM words'
        )
        if row['id'] != exclude_id
    )


@app.post('/add')
def add():
    data = fields()

    with connect() as conn:
        conn.execute('BEGIN IMMEDIATE')

        if word_exists(conn, data[0]):
            return back(csv_result='すでに登録されています。')

        cursor = conn.execute(
            """INSERT INTO words(
                   word,
                   meaning,
                   example,
                   phonetic,
                   sentence,
                   part_of_speech
               )
               VALUES (?, ?, ?, ?, ?, ?)""",
            data
        )

        save_word_lists(conn, cursor.lastrowid)

    return back()


@app.post('/edit/<int:word_id>')
def edit(word_id):
    data = fields()

    with connect() as conn:
        conn.execute('BEGIN IMMEDIATE')

        if not conn.execute(
            'SELECT id FROM words WHERE id=?',
            (word_id,)
        ).fetchone():
            abort(404)

        if word_exists(conn, data[0], exclude_id=word_id):
            return back(csv_result='すでに登録されています。')

        conn.execute(
            """UPDATE words
               SET word=?,
                   meaning=?,
                   example=?,
                   phonetic=?,
                   sentence=?,
                   part_of_speech=?
               WHERE id=?""",
            (*data, word_id)
        )

        save_word_lists(conn, word_id)

    return back(_anchor=f'word-{word_id}')


@app.post('/status/<int:word_id>')
def change_status(word_id):
    status = request.form.get('status', type=int)

    if status not in STATUS:
        abort(400)

    with connect() as conn:
        cursor = conn.execute(
            'UPDATE words SET status=? WHERE id=?',
            (status, word_id)
        )

        if cursor.rowcount == 0:
            abort(404)

        counts = dict(conn.execute(
            'SELECT status, COUNT(*) FROM words GROUP BY status'
        ).fetchall())

    if request.headers.get('X-Requested-With') == 'fetch':
        return jsonify(counts=counts)

    return back()


@app.post('/delete/<int:word_id>')
def delete(word_id):
    with connect() as conn:
        cursor = conn.execute(
            'DELETE FROM words WHERE id=?',
            (word_id,)
        )

        if cursor.rowcount == 0:
            abort(404)

    return back()


@app.post('/lists/add')
def add_list():
    name = request.form.get('name', '').strip()

    if not name:
        abort(400, 'リスト名を入力してください。')

    with connect() as conn:
        conn.execute(
            'INSERT OR IGNORE INTO lists(name) VALUES (?)',
            (name,)
        )

    return back()


@app.post('/lists/delete/<int:list_id>')
def delete_list(list_id):
    with connect() as conn:
        conn.execute(
            'DELETE FROM lists WHERE id=?',
            (list_id,)
        )

    return redirect(url_for('index'))


# ========================================
# CSVインポート
# ========================================

@app.post('/csv/import')
def import_csv():
    file = request.files.get('csv_file')

    if not file or not file.filename:
        return back(csv_result='CSVファイルを選択してください。')

    if not file.filename.lower().endswith('.csv'):
        return back(csv_result='CSVファイルを指定してください。')

    # ファイルサイズ上限：5MB
    limit = 5 * 1024 * 1024
    raw = file.stream.read(limit + 1)

    if len(raw) > limit:
        return back(csv_result='ファイルサイズが5MBを超えています。')

    try:
        content = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return back(csv_result='UTF-8形式のCSVを指定してください。')

    reader = csv.DictReader(
        io.StringIO(content, newline=''),
        strict=True
    )

    added = 0
    skipped = 0
    invalid = 0

    try:
        headers = reader.fieldnames

        if not headers:
            return back(csv_result='CSVが空です。')

        reader.fieldnames = [
            name.strip().lower()
            for name in headers
        ]

        if len(set(reader.fieldnames)) != len(reader.fieldnames):
            return back(csv_result='CSVの列名が重複しています。')

        if not {'word', 'meaning'}.issubset(reader.fieldnames):
            return back(
                csv_result='wordとmeaningの列が必要です。'
            )

        with connect() as conn:

            # 同時書き込みによる重複登録を防止
            conn.execute('BEGIN IMMEDIATE')

            existing = {
                row['word'].strip().casefold()
                for row in conn.execute(
                    'SELECT word FROM words'
                )
            }

            for row in reader:

                if None in row:
                    invalid += 1
                    continue

                word = (row.get('word') or '').strip()
                meaning = (row.get('meaning') or '').strip()
                example = (row.get('example') or '').strip()
                phonetic = (row.get('phonetic') or '').strip()
                sentence = (row.get('sentence') or '').strip()

                if not word or not meaning:
                    invalid += 1
                    continue

                # 品詞の読み込み
                raw_pos = (
                    row.get('part_of_speech') or ''
                ).split(',')

                if any(
                    v.strip().lower() not in POS
                    for v in raw_pos
                    if v.strip()
                ):
                    invalid += 1
                    continue

                part_of_speech = normalize_pos(raw_pos)

                key = word.casefold()

                if key in existing:
                    skipped += 1
                    continue

                cursor = conn.execute('''
                    INSERT INTO words(
                        word,
                        meaning,
                        example,
                        phonetic,
                        sentence,
                        part_of_speech,
                        status
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 0)
                ''', (
                    word,
                    meaning,
                    example,
                    phonetic,
                    sentence,
                    part_of_speech
                ))

                save_word_lists(
                    conn,
                    cursor.lastrowid
                )

                existing.add(key)
                added += 1

    except csv.Error:
        return back(
            csv_result='CSVの形式が不正です。登録を中止しました。'
        )

    return back(
        csv_result=(
            f'新規登録：{added}件 / '
            f'重複スキップ：{skipped}件 / '
            f'入力不備：{invalid}件'
        )
    )


# ========================================
# CSVエクスポート
# ========================================

@app.get('/csv/export')
def export_csv():
    list_id = request.args.get('list_id', 'all')

    sql = '''
        SELECT
            word,
            phonetic,
            meaning,
            example,
            sentence,
            part_of_speech
        FROM words
    '''

    params = []

    if list_id.isdigit():
        sql += '''
            WHERE id IN (
                SELECT word_id
                FROM word_lists
                WHERE list_id=?
            )
        '''
        params.append(int(list_id))

    sql += ' ORDER BY word COLLATE NOCASE, id'

    with connect() as conn:
        rows = conn.execute(
            sql, params
        ).fetchall()

    output = io.StringIO(newline='')
    writer = csv.writer(output)

    writer.writerow([
        'word',
        'phonetic',
        'meaning',
        'example',
        'sentence',
        'part_of_speech'
    ])

    for row in rows:
        writer.writerow([
            row['word'],
            row['phonetic'],
            row['meaning'],
            row['example'],
            row['sentence'],
            row['part_of_speech']
        ])

    # Excelでの文字化け対策
    content = output.getvalue().encode('utf-8-sig')

    return Response(
        content,
        content_type='text/csv; charset=utf-8',
        headers={
            'Content-Disposition':
                'attachment; filename="english_words.csv"'
        }
    )


init_db()

if __name__ == '__main__':
    app.run(
        host='0.0.0.0',
        port=5003,
        debug=False
    )