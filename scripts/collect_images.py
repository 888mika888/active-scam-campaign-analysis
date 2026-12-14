#!/usr/bin/env python3
"""Download the images a campaign config refers to (GET only), verify their magic bytes,
write a manifest, and build a local contact sheet page (our own HTML, local files only).

Usage:
    python -I collect_images.py <config.json> <out_dir>
"""
import hashlib
import json
import os
import sys
import urllib.request

UA = ('Mozilla/5.0 (Linux; Android 14; Pixel 8 Build/AP2A.240805.005; wv) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Version/4.0 Chrome/130.0.0.0 Mobile Safari/537.36 WhatsApp/2.24.20.89 A')


def main():
    cfg_path, out_dir = sys.argv[1:3]
    os.makedirs(out_dir, exist_ok=True)
    with open(cfg_path, encoding='utf-8') as fh:
        cfg = json.load(fh)
    items = []
    for i, u in enumerate(cfg.get('images', [])):
        items.append(('images_%02d' % i, 'header / stage image [%d]' % i, u))
    for i, u in enumerate(cfg.get('prize', [])):
        items.append(('prize_%02d' % i, 'prize image (unused by this kit version)' if i else 'prize image', u))
    for i, cm in enumerate(cfg.get('comments', [])):
        avatar = next((x for x in cm if isinstance(x, str) and x.startswith(('http://', 'https://'))), None)
        if avatar is None:
            print('NO AVATAR URL in comment %d -> skipped' % i)
            continue
        items.append(('avatar_%02d' % i, 'avatar of fake comment "%s"' % cm[1], avatar))
    rows = []
    seen = {}
    for name, role, url in items:
        if url in seen:
            rows.append((name, role, url, 'same file as ' + seen[url], '', ''))
            continue
        req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'image/webp,image/*;q=0.8,*/*;q=0.5'})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = resp.read()
                status = resp.status
        except Exception as exc:
            print('FAILED %-10s %s (%r)' % (name, url, exc))
            continue
        kind = 'unknown'
        if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
            kind = 'webp'
        elif data[:3] == b'\xff\xd8\xff':
            kind = 'jpeg'
        elif data[:8] == b'\x89PNG\r\n\x1a\n':
            kind = 'png'
        elif data[:6] in (b'GIF87a', b'GIF89a'):
            kind = 'gif'
        if kind == 'unknown':
            # never save something that is not an image under an image name
            print('NOT AN IMAGE %-10s %s (%d bytes, starts %r) -> skipped' % (name, url, len(data), data[:12]))
            continue
        path = os.path.join(out_dir, name + '.' + kind)
        with open(path, 'wb') as fh:
            fh.write(data)
        seen[url] = name
        sha = hashlib.sha256(data).hexdigest()
        rows.append((name + '.' + kind, role, url, 'HTTP %d' % status, str(len(data)), sha))
        print('ok     %-16s %-7s %7d bytes  %s' % (name + '.' + kind, kind, len(data), role))
    with open(os.path.join(out_dir, '_manifest.tsv'), 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('file\trole\turl\tnote\tbytes\tsha256\n')
        for r in rows:
            fh.write('\t'.join(r) + '\n')
    cards = ''.join(
        '<figure><img src="%s"><figcaption><b>%s</b><br>%s</figcaption></figure>' % (r[0], r[0], r[1])
        for r in rows if r[4])
    html = ('<!doctype html><meta charset="utf-8"><title>campaign images</title>'
            '<style>body{margin:0;padding:16px;font:12px/1.35 Segoe UI,Arial,sans-serif;background:#f4f4f4;color:#111}'
            'h1{font-size:18px;margin:0 0 4px}p{margin:0 0 14px;color:#444}'
            '.grid{display:grid;grid-template-columns:repeat(5,1fr);gap:10px}'
            'figure{margin:0;background:#fff;border:1px solid #ccc;border-radius:6px;overflow:hidden}'
            'img{display:block;width:100%;height:170px;object-fit:contain;background:#fff}'
            'figcaption{padding:6px 8px;border-top:1px solid #e3e3e3;word-break:break-all}</style>'
            '<h1>Campaign images referenced by the config (project "ghc", Migros lure)</h1>'
            '<p>Thumbnails of the files saved next to this sheet. Captions give the file name and its role in the kit.</p>'
            '<div class="grid">' + cards + '</div>')
    with open(os.path.join(out_dir, 'contact-sheet.html'), 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(html)
    print('saved %d image files, %d entries' % (len(seen), len(rows)))


if __name__ == '__main__':
    main()
