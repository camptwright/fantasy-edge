import json

from src.services import sealed_source_cache as cache
from src.services.release_manifest import build


def seal(root):
    (root/'release-manifest.json').write_text(json.dumps(build(root)))


def test_only_sealed_source_recipes_are_cached_and_hot_edits_invalidate(tmp_path):
    source=tmp_path/'src';source.mkdir()
    file=source/'example.py';file.write_text('VALUE = 1\n')
    calls=[]
    def recipe():
        calls.append(1)
        return file.read_text()
    assert cache.recipe('test',recipe,root=tmp_path)=='VALUE = 1\n'
    assert cache.recipe('test',recipe,root=tmp_path)=='VALUE = 1\n'
    assert len(calls)==2  # development is always uncached
    seal(tmp_path)
    assert cache.recipe('test',recipe,root=tmp_path)=='VALUE = 1\n'
    assert cache.recipe('test',recipe,root=tmp_path)=='VALUE = 1\n'
    assert len(calls)==3
    file.write_text('VALUE = 2\n')
    assert cache.recipe('test',recipe,root=tmp_path)=='VALUE = 2\n'
    assert len(calls)==4
    seal(tmp_path)
    cache.recipe('test',recipe,root=tmp_path)
    cache.recipe('test',recipe,root=tmp_path)
    assert len(calls)==5


def test_added_source_invalidates_seal_but_mutable_data_is_never_part_of_recipe(tmp_path):
    source=tmp_path/'src';source.mkdir()
    (source/'example.py').write_text('VALUE=1')
    raw=tmp_path/'raw';raw.mkdir()
    seal(tmp_path)
    assert cache.release_identity(tmp_path)
    (raw/'forecast.json').write_text('{"points":12}')
    assert cache.release_identity(tmp_path)
    (source/'new.py').write_text('NEW=1')
    assert cache.release_identity(tmp_path) is None


def test_corrupt_or_symlinked_seal_is_not_trusted(tmp_path):
    seal(tmp_path)
    path=tmp_path/'release-manifest.json'
    payload=json.loads(path.read_text());payload['release_id']='bad'
    path.write_text(json.dumps(payload))
    assert cache.release_identity(tmp_path) is None
    path.unlink()
    other=tmp_path/'other.json';other.write_text(json.dumps(build(tmp_path)))
    path.symlink_to(other)
    assert cache.release_identity(tmp_path) is None


def test_first_source_in_preexisting_empty_directory_invalidates_seal(tmp_path):
    (tmp_path/'config').mkdir()
    (tmp_path/'src').mkdir()
    (tmp_path/'src'/'example.py').write_text('VALUE=1')
    seal(tmp_path)
    assert cache.release_identity(tmp_path)
    (tmp_path/'config'/'first.json').write_text('{}')
    assert cache.release_identity(tmp_path) is None
