"""Cache source-derived delivery recipes only inside a content-sealed release.

Development remains uncached. This does not replace explicit drift audits and
never caches mutable forecasts, source revisions, player data, or qualification.
"""
from functools import lru_cache
from pathlib import Path
import hashlib
import json
import os
import time

# File metadata younger than this cannot prove a file unchanged: filesystem
# clocks are coarse (a few ms in containers), so an edit inside the same tick
# that keeps the size leaves (mtime, size, inode) identical. Such "racily
# clean" entries get a full content audit instead of the cached one - git's
# answer to the same problem.
RACY_NS = 2_000_000_000


@lru_cache(maxsize=8)
def _release(path, stamp):
    try:
        seal=json.loads(Path(path).read_text())
        identity={k:seal[k] for k in ('schema','files','python','packaged_models')}
        encoded=json.dumps(identity,sort_keys=True,separators=(',',':')).encode()
        if seal['schema']==1 and hashlib.sha256(encoded).hexdigest()==seal['release_id']:
            return seal['release_id'],tuple(sorted(seal['files']))
    except (OSError,ValueError,TypeError,KeyError):
        pass
    return None


def release_identity(root):
    path=Path(root)/'release-manifest.json'
    try:
        stat=path.stat()
        if path.is_symlink():return None
        now=time.time_ns()
        racy=now-stat.st_mtime_ns<RACY_NS
        sealed=(_release.__wrapped__ if racy else _release)(str(path),(stat.st_mtime_ns,stat.st_size,stat.st_ino))
        if sealed is None:return None
        identity,files=sealed
        # Cheap file/directory metadata guards also catch accidental hot edits.
        # A change triggers a full content audit, never a silently reused recipe.
        from scripts.release_audit import TREES
        parents={'.'}|{str(Path(name).parent) for name in files}
        # Empty source directories matter too: their first new file must
        # invalidate the cached verification, as must newly added subtrees.
        for tree in TREES:
            for directory,children,_ in os.walk(Path(root)/tree):
                if Path(directory).is_symlink():return None
                children[:]=[name for name in children if not name.startswith('.') and name!='__pycache__']
                if any((Path(directory)/name).is_symlink() for name in children):return None
                parents.add(str(Path(directory).relative_to(root)))
        stamps=[]
        for name in sorted(set(files)|parents):
            target=Path(root)/name
            if target.is_symlink():return None
            item=target.stat()
            stamps.append((name,item.st_mtime_ns,item.st_size,item.st_ino))
        racy=racy or any(now-mtime<RACY_NS for _,mtime,_,_ in stamps)
        verify=_verified.__wrapped__ if racy else _verified
        return identity if verify(str(root),identity,tuple(stamps)) else None
    except OSError:
        return None


@lru_cache(maxsize=8)
def _verified(root, identity, stamps):
    from scripts.release_audit import source_files
    try:
        seal=json.loads((Path(root)/'release-manifest.json').read_text())
        return seal.get('release_id')==identity and source_files(Path(root))==seal['files']
    except (OSError,ValueError,TypeError,KeyError):
        return False


@lru_cache(maxsize=32)
def _value(namespace, release, build):
    return build()


def recipe(namespace, build, *, root=None):
    root=Path(root or Path(__file__).resolve().parents[2])
    identity=release_identity(root)
    return _value(namespace,identity,build) if identity else build()


def diagnostics():
    info=_value.cache_info()
    return {'scope':'sealed_delivery_source_recipes_only','hits':info.hits,
            'misses':info.misses,'entries':info.currsize,
            'drift_detection':'explicit_release_audit_not_ordinary_forecast_reads'}
