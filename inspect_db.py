import sqlite3, os, json, datetime

def inspect_db(db_path):
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    # total rows
    cur.execute('SELECT COUNT(*) FROM question_logs')
    total = cur.fetchone()[0]
    # distinct user_id
    cur.execute('SELECT DISTINCT user_id FROM question_logs')
    users = [row[0] for row in cur.fetchall()]
    # distinct categories
    cur.execute('SELECT DISTINCT category FROM question_logs')
    cats = [row[0] for row in cur.fetchall()]
    # sample first 5 rows
    cur.execute('SELECT id, user_id, category, timestamp FROM question_logs ORDER BY id LIMIT 5')
    sample = cur.fetchall()
    conn.close()
    return {
        'total_rows': total,
        'distinct_user_id': users,
        'distinct_categories': cats,
        'sample_rows': sample,
    }

if __name__ == '__main__':
    db_path = r'C:\Users\ARIFAH SHAFYA\Downloads\rag-kurikulum\users.db'
    data = inspect_db(db_path)
    print('Total rows:', data['total_rows'])
    print('Distinct user_id:', data['distinct_user_id'])
    print('Distinct categories:', data['distinct_categories'])
    print('Sample rows:')
    for row in data['sample_rows']:
        print(row)
