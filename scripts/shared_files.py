#!/usr/bin/env python3
"""Keep the files shared by the three sister sites in step.

The three sites (Software Engineering, Enterprise Computing, Computing Technology 7-10) share some
core files: the lab kit, the diagram kit, main.js and so on. scripts/shared-files.json (identical in
all three repos) lists each shared file, the sites that use it and the SHA-256 of its shared content.

A shared file is byte-identical on every site except inside marked blocks. A block starts with a
comment line containing "site-config:start" and ends with one containing "site-config:end"; the lines
between hold that site's own values (for example `const THEME_KEY = 'ec-theme';`).

Hashes are taken with the inside of every such block removed, so the blocks may differ.

    python3 scripts/shared_files.py check    # this repo's shared files match the manifest (check-site.py runs this)
    python3 scripts/shared_files.py status   # compare with the sibling checkouts next to this one
    python3 scripts/shared_files.py sync     # copy this repo's shared files to the siblings, keeping their
                                             # site-config blocks, and record the new hashes in all three
"""
import hashlib
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = os.path.join(ROOT, 'scripts', 'shared-files.json')
# A marker is a comment line (/* ... */ in JS and CSS, # in Python) naming site-config:start or :end.
# BLOCK matches one block: the start line, everything up to the end line, and that line.
START = r'^[ \t]*(?:/\*|#)[ \t]*site-config:start[^\n]*\n'
END = r'^[ \t]*(?:/\*|#)[ \t]*site-config:end[^\n]*$'
BLOCK = re.compile('(' + START + ')(.*?)(' + END + ')', re.S | re.M)


def load_manifest(root=ROOT):
    with open(os.path.join(root, 'scripts', 'shared-files.json'), encoding='utf-8') as f:
        return json.load(f)


def this_site(manifest, root=ROOT):
    """The site key (se, ec, ct) for a checkout: from its folder name, else from its git remote."""
    names = {v.lower(): k for k, v in manifest['repos'].items()}
    base = os.path.basename(os.path.abspath(root)).lower()
    if base in names:
        return names[base]
    try:
        url = subprocess.run(['git', '-C', root, 'remote', 'get-url', 'origin'], capture_output=True, text=True).stdout.lower()
        for name, key in names.items():
            if re.search(r'[/:]' + re.escape(name) + r'(?:\.git)?/?\s*$', url):
                return key
    except OSError:
        pass
    sys.exit(f'shared_files.py: cannot tell which site {root} is (folder or remote should be one of {sorted(manifest["repos"].values())})')


def blocks(text):
    return [m.group(2) for m in BLOCK.finditer(text)]


def shared_part(text):
    """The file with the inside of every site-config block removed."""
    return BLOCK.sub(lambda m: m.group(1) + m.group(3), text)


def digest(path):
    with open(path, encoding='utf-8') as f:
        text = f.read()
    starts, ends = len(re.findall(START, text, re.M)), len(re.findall(END, text, re.M))
    if starts != ends or starts != len(blocks(text)):
        raise ValueError(f'{path}: unmatched site-config markers')
    return hashlib.sha256(shared_part(text).encode('utf-8')).hexdigest()


def files_for(manifest, site):
    return [f for f, spec in manifest['files'].items() if site in spec['sites']]


def check(root=ROOT):
    """Problems with this repo's shared files, as a list of messages (empty when all is well)."""
    manifest = load_manifest(root)
    site = this_site(manifest, root)
    problems = []
    for rel in files_for(manifest, site):
        path = os.path.join(root, rel)
        if not os.path.exists(path):
            problems.append(f'{rel}: listed in scripts/shared-files.json but missing')
            continue
        try:
            h = digest(path)
        except ValueError as e:
            problems.append(str(e)); continue
        if h != manifest['files'][rel]['sha256']:
            problems.append(f'{rel}: differs from the shared copy recorded in scripts/shared-files.json. '
                            f'Edit it in one repo, then run `python3 scripts/shared_files.py sync` to copy it to the '
                            f'sister repos (only the site-config block may differ between sites)')
    return problems


def siblings(manifest, root=ROOT):
    parent = os.path.dirname(os.path.abspath(root))
    found = {}
    for key, name in manifest['repos'].items():
        path = os.path.join(parent, name)
        if os.path.isdir(os.path.join(path, 'scripts')):
            found[key] = path
    return found


def splice(source_text, target_text, rel):
    """Source text with the target's site-config blocks put back in place of the source's."""
    tb = blocks(target_text)
    sb = blocks(source_text)
    if len(tb) != len(sb):
        raise ValueError(f'{rel}: the source has {len(sb)} site-config block(s) and the target {len(tb)}; '
                         f'add matching blocks by hand first')
    it = iter(tb)
    return BLOCK.sub(lambda m: m.group(1) + next(it) + m.group(3), source_text)


def sync(root=ROOT):
    manifest = load_manifest(root)
    site = this_site(manifest, root)
    repos = siblings(manifest, root)
    for rel, spec in manifest['files'].items():
        if site in spec['sites']:
            spec['sha256'] = digest(os.path.join(root, rel))
    # Work out every write first, so a problem stops the sync before anything changes.
    writes = []
    for key, path in repos.items():
        if key == site:
            continue
        for rel, spec in manifest['files'].items():
            if key not in spec['sites'] or site not in spec['sites']:
                continue
            src = open(os.path.join(root, rel), encoding='utf-8').read()
            dst_path = os.path.join(path, rel)
            dst = open(dst_path, encoding='utf-8').read() if os.path.exists(dst_path) else src
            try:
                new = splice(src, dst, rel)
            except ValueError as e:
                sys.exit(f'{manifest["repos"][key]}: {e}')
            if new != dst:
                writes.append((dst_path, new, f'{manifest["repos"][key]}/{rel}'))
    for dst_path, new, _ in writes:
        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        with open(dst_path, 'w', encoding='utf-8') as f:
            f.write(new)
    changed = [label for _, _, label in writes]
    # Files this repo does not use: take the hash from the siblings, which must agree.
    for rel, spec in manifest['files'].items():
        if site in spec['sites']:
            continue
        found = {k: digest(os.path.join(p, rel)) for k, p in repos.items() if k in spec['sites'] and os.path.exists(os.path.join(p, rel))}
        if len(set(found.values())) > 1:
            sys.exit(f'{rel}: the copies in {", ".join(manifest["repos"][k] for k in found)} differ; '
                     f'run sync from one of those repos instead')
        if found:
            spec['sha256'] = next(iter(found.values()))
    text = json.dumps(manifest, indent=2, ensure_ascii=False) + '\n'
    for key, path in list(repos.items()) + [(site, root)]:
        with open(os.path.join(path, 'scripts', 'shared-files.json'), 'w', encoding='utf-8') as f:
            f.write(text)
    missing = sorted(set(manifest['repos']) - set(repos) - {site})
    print(f'Synced from {manifest["repos"][site]}.')
    print('Updated: ' + (', '.join(changed) if changed else 'nothing (already in step)'))
    if missing:
        print('Not found next to this checkout, so not updated: ' + ', '.join(manifest['repos'][k] for k in missing))
    print("Next: run each repo's scripts/site-chrome.py (it refreshes the ?v= hashes) and scripts/check-site.py.")


def status(root=ROOT):
    manifest = load_manifest(root)
    repos = siblings(manifest, root)
    drift = 0
    for rel, spec in manifest['files'].items():
        row = []
        for key in spec['sites']:
            path = repos.get(key)
            if not path:
                row.append(f'{key}:?'); continue
            p = os.path.join(path, rel)
            h = digest(p) if os.path.exists(p) else 'missing'
            ok = h == spec['sha256']
            drift += not ok
            row.append(f'{key}:{"ok" if ok else "DIFFERS"}')
        print(f'{rel:32} ' + '  '.join(row))
    return drift


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'check'
    if cmd == 'check':
        probs = check()
        for p in probs:
            print('FAIL ' + p)
        print('Shared files match scripts/shared-files.json.' if not probs else f'{len(probs)} shared file problem(s).')
        sys.exit(1 if probs else 0)
    elif cmd == 'sync':
        sync()
    elif cmd == 'status':
        sys.exit(1 if status() else 0)
    else:
        sys.exit(__doc__)
