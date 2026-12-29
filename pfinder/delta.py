"""Cloud-only incremental snapshots. Every local .lhb remains self-contained.

Pack changed blocks together, keep content hashes and filenames inside the
encrypted index, and publish the index last. No previous index is needed for
restore. Never overwrite or remove a pack, even on an interrupted upload.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
import uuid
import zipfile
import zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .snapshots import BackupError, MAX_BYTES, PATTERN, key, seal, unseal

INDEX = b'LinkHub-Index-1\n'
PACK = b'LinkHub-Pack-1\n'
INDEX_LIMIT = 96 * 1024**2
BLOCK = 512 * 1024
BATCH = 4 * 1024**2
PACK_LIMIT = BATCH + 1024
PACK_ID = re.compile('[0-9a-f]{32}')
PREFIX = 'packs-v1/'


def _encrypt(cipher, raw, aad):
    nonce = os.urandom(12)
    return nonce + cipher.encrypt(nonce, raw, aad)


def _decrypt(cipher, data, aad):
    return cipher.decrypt(data[:12], data[12:], aad)


def _open(remote, name, password):
    if not name.endswith('.idx') or not PATTERN.fullmatch(name[:-4]):
        raise BackupError('无效的增量备份名')
    blob = remote.read_object(name, INDEX_LIMIT)
    header = blob[:len(INDEX) + 16]
    if not header.startswith(INDEX) or len(blob) < len(header) + 28:
        raise BackupError('云端备份索引格式错误')
    cipher = AESGCM(key(password, header[-16:]))
    plain = _decrypt(cipher, blob[len(header):], header + name.encode())
    index = json.loads(plain)
    if not isinstance(index, dict) or not isinstance(index.get('files'), dict) or len(index['files']) > 250000:
        raise BackupError('云端备份索引异常')
    return header, cipher, index


def _pack_name(pid):
    if not isinstance(pid, str) or not PACK_ID.fullmatch(pid):
        raise BackupError('云端备份数据块编号错误')
    return PREFIX + pid


def _manifest(data):
    # The validated local manifest changes its creation time on every run.
    obj = json.loads(data)
    obj.pop('created', None)
    return json.dumps(obj, sort_keys=True, separators=(',', ':')).encode()


def upload(remote, src, password):
    if not PATTERN.fullmatch(src.name):
        raise BackupError('无法识别的本地备份')
    previous = next((o['name'] for o in remote.listing() if o['name'].endswith('.idx')), None)
    base = None
    if previous:
        try:
            base = _open(remote, previous, password)
        except InvalidTag:
            # A new password must never reuse data encrypted with an old key.
            base = None
    if base:
        header, cipher, old = base
        available = remote.pack_sizes()
    else:
        header = INDEX + os.urandom(16)
        cipher = AESGCM(key(password, header[-16:]))
        old, available = {}, {}
    blocks, files, sizes = {}, {}, {}
    pending = bytearray()
    pid = uuid.uuid4().hex
    sent = reused = 0

    def flush():
        nonlocal sent, pid
        if not pending:
            return
        encoded = _encrypt(cipher, bytes(pending), PACK + pid.encode())
        remote.put_new(_pack_name(pid), encoded)
        sent += len(encoded)
        sizes[pid] = len(encoded)
        pending.clear()
        pid = uuid.uuid4().hex

    with tempfile.TemporaryDirectory(prefix='lh-delta-') as scratch:
        raw = Path(scratch) / 'local.zip'
        unseal(src, raw, password)
        with zipfile.ZipFile(raw) as z:
            metadata = _manifest(z.read('manifest.json'))
            for entry in z.infolist():
                if entry.filename == 'manifest.json':
                    continue
                refs = files[entry.filename] = []
                with z.open(entry) as stream:
                    while chunk := stream.read(BLOCK):
                        digest = sha256(chunk).hexdigest()
                        refs.append(digest)
                        if digest in blocks:
                            reused += len(chunk)
                            continue
                        existing = old.get('blocks', {}).get(digest)
                        if existing:
                            pack = existing[0]
                            size = available.get(_pack_name(pack))
                            if size and size == old['sizes'].get(pack):
                                sizes[pack] = size
                                blocks[digest] = existing
                                reused += len(chunk)
                                continue
                        piece = zlib.compress(chunk, 3)
                        if len(pending) + len(piece) > BATCH:
                            flush()
                        blocks[digest] = [pid, len(pending), len(piece)]
                        pending.extend(piece)
            flush()
            if (not sent and old.get('files') == files
                    and old.get('metadata') == sha256(metadata).hexdigest()):
                return previous, 0, reused
            index = dict(files=files, blocks=blocks, sizes=sizes,
                         metadata=sha256(metadata).hexdigest(), manifest=json.loads(z.read('manifest.json')))
    name = src.name + '.idx'
    plain = json.dumps(index, separators=(',', ':'), ensure_ascii=False).encode()
    if len(plain) + len(header) + 28 > INDEX_LIMIT:
        raise BackupError('备份索引过大，请使用完整上传')
    data = header + _encrypt(cipher, plain, header + name.encode())
    remote.put_new(name, data)
    return name, sent + len(data), reused


def download(remote, name, dest, password):
    try:
        _, cipher, index = _open(remote, name, password)
        with tempfile.TemporaryDirectory(prefix='lh-join-') as tmp:
            raw = Path(tmp) / 'local.zip'
            total = 0
            with zipfile.ZipFile(raw, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=3) as z:
                for path, refs in index['files'].items():
                    if not isinstance(path, str) or path == 'manifest.json' or not isinstance(refs, list):
                        raise BackupError('备份条目错误')
                    with z.open(path, 'w', force_zip64=True) as stream:
                        for digest in refs:
                            pid, offset, size = index['blocks'][digest]
                            obj = _pack_name(pid)
                            cache = Path(tmp) / pid
                            if not cache.exists():
                                blob = remote.read_object(obj, PACK_LIMIT)
                                if len(blob) != index['sizes'][pid]:
                                    raise BackupError('数据包大小不符')
                                cache.write_bytes(_decrypt(cipher, blob, PACK + pid.encode()))
                            if not (0 <= offset < BATCH and 0 < size <= BATCH - offset):
                                raise BackupError('数据块范围错误')
                            with cache.open('rb') as f:
                                f.seek(offset)
                                decompressor = zlib.decompressobj()
                                chunk = decompressor.decompress(f.read(size), BLOCK + 1)
                            total += len(chunk)
                            if (not decompressor.eof or len(chunk) > BLOCK or total > MAX_BYTES
                                    or sha256(chunk).hexdigest() != digest):
                                raise BackupError('备份数据块校验失败')
                            stream.write(chunk)
                z.writestr('manifest.json', json.dumps(index['manifest'], ensure_ascii=False).encode())
            # Existing restore validation verifies all paths, file hashes and DBs.
            seal(raw, dest, password)
    except InvalidTag:
        raise BackupError('迁移密码错误或云端备份已损坏') from None
    except (ValueError, KeyError, TypeError, zlib.error):
        raise BackupError('备份索引或数据块异常') from None
