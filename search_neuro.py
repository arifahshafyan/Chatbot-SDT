import json
for line in open('output/rps_chunks.jsonl', encoding='utf-8'):
    c = json.loads(line)
    nama = c.get('nama_mk')
    if nama and 'neuro' in nama.lower():
        text = c.get('text', '')
        if 'kasus' in text.lower() or 'studi' in text.lower():
            print(f"[{c.get('chunk_type')}] {text}")
            print('---')
