"""POLYSPAN_HOME: every file Polyspan writes on its own goes to one folder, never to the working directory."""
import json
import os
import subprocess
import sys

import pytest

from services import paths

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_without_polyspan_home_the_project_folder_is_the_home(monkeypatch):
    monkeypatch.delenv('POLYSPAN_HOME', raising=False)
    assert paths.home() == ROOT
    assert paths.resolve('data/tracking.db') == os.path.join(ROOT, 'data', 'tracking.db')


def test_with_polyspan_home_relative_paths_go_there(monkeypatch, tmp_path):
    monkeypatch.setenv('POLYSPAN_HOME', str(tmp_path))
    assert paths.home() == str(tmp_path)
    assert paths.resolve('logs/x.log') == os.path.join(str(tmp_path), 'logs', 'x.log')


def test_absolute_memory_and_empty_paths_are_left_alone(monkeypatch, tmp_path):
    monkeypatch.setenv('POLYSPAN_HOME', str(tmp_path))
    absolute = os.path.join(str(tmp_path), 'elsewhere', 'a.db')
    assert paths.resolve(absolute) == absolute
    assert paths.resolve(':memory:') == ':memory:'
    assert paths.resolve('') == '' and paths.resolve(None) is None


def _child(home, cwd, code, extra_env=None):
    env = {k: v for k, v in os.environ.items()
           if k not in ('POLYSPAN_ENV_FILE', 'DRY_RUN', 'ENABLE_EMAIL_SENDING', 'TEMPLATES_DIR')
           and not k.startswith('TRACKING_')}
    env['POLYSPAN_HOME'] = str(home)
    env.update(extra_env or {})
    out = subprocess.run([sys.executable, '-c', f"import sys; sys.path.insert(0, {ROOT!r}); {code}"],
                         cwd=str(cwd), env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-800:]
    return out.stdout


def test_a_process_started_elsewhere_writes_logs_db_and_lock_into_the_home(tmp_path):
    home, cwd = tmp_path / 'home', tmp_path / 'somewhere-else'
    home.mkdir()
    cwd.mkdir()
    code = ("import main, json; "
            "store, settings = main.build_store(); "
            "from services.logger import get_logger; get_logger('t').info('hello'); "
            "from services.run_lock import RunLock; l = RunLock(main.LOCK_PATH); l.acquire(); l.release(); "
            "print(json.dumps({'db': settings.db_path, 'lock': main.LOCK_PATH, 'log': main.REFRESH_LOG}))")
    reported = json.loads(_child(home, cwd, code).strip().splitlines()[-1])
    assert reported['db'] == os.path.join(str(home), 'data', 'tracking.db')
    assert reported['lock'].startswith(str(home)) and reported['log'].startswith(str(home))
    assert (home / 'data' / 'tracking.db').is_file()
    assert (home / 'data' / 'polyspan.lock').is_file()
    assert (home / 'logs' / 'execution.log').is_file()
    assert list(cwd.iterdir()) == []                     # nothing was written into the working directory


def test_the_env_file_of_the_home_is_used_and_its_safe_defaults_hold(tmp_path):
    home = tmp_path / 'home'
    home.mkdir()
    code = "import config; print(config.DRY_RUN, config.ENABLE_EMAIL_SENDING, config.TEMPLATES_DIR)"
    dry, enabled, templates = _child(home, tmp_path, code).split()
    assert (dry, enabled) == ('True', 'False')           # no .env in the home: the code defaults are safe
    assert templates == os.path.join(str(home), 'templates')
    (home / '.env').write_text('TEMPLATES_DIR=my-templates\n', encoding='utf-8')
    dry, enabled, templates = _child(home, tmp_path, code).split()
    assert (dry, enabled) == ('True', 'False')
    assert templates == os.path.join(str(home), 'my-templates')


def test_importing_the_logger_creates_no_folder(tmp_path):
    home = tmp_path / 'home'
    home.mkdir()
    _child(home, tmp_path, "import services.logger")
    assert list(home.iterdir()) == []


# Issue 32: a home folder whose path contains spaces, and a relative POLYSPAN_HOME.

_DERIVED_PATHS = ("import main, json, config; from services.envfile import env_file; "
                  "store, settings = main.build_store(); "
                  "from services.logger import log_dir; "
                  "print(json.dumps({'db': settings.db_path, 'lock': main.LOCK_PATH, 'log': log_dir(), "
                  "'refresh_log': main.REFRESH_LOG, 'env': env_file(), 'templates': config.TEMPLATES_DIR}))")


def _derived_paths(home, cwd):
    return json.loads(_child(home, cwd, _DERIVED_PATHS).strip().splitlines()[-1])


def test_a_home_with_spaces_in_its_path_holds_every_derived_path(tmp_path):
    home = tmp_path / 'Polyspan Data' / 'user name with spaces'
    home.mkdir(parents=True)
    cwd = tmp_path / 'another folder'
    cwd.mkdir()
    reported = _derived_paths(home, cwd)
    for name, path in reported.items():
        assert os.path.isabs(path), (name, path)
        assert os.path.commonpath([path, str(home)]) == str(home), (name, path)
    assert reported['db'] == os.path.join(str(home), 'data', 'tracking.db')
    assert reported['lock'] == os.path.join(str(home), 'data', 'polyspan.lock')
    assert reported['env'] == os.path.join(str(home), '.env')
    assert (home / 'data' / 'tracking.db').is_file()
    assert list(cwd.iterdir()) == []


def test_sub_paths_with_spaces_are_resolved_inside_the_home(monkeypatch, tmp_path):
    home = tmp_path / 'my polyspan'
    monkeypatch.setenv('POLYSPAN_HOME', str(home))
    assert paths.resolve('my data/tracking db.sqlite') == os.path.join(str(home), 'my data', 'tracking db.sqlite')


def test_surrounding_spaces_in_polyspan_home_are_ignored(monkeypatch, tmp_path):
    monkeypatch.setenv('POLYSPAN_HOME', f'  {tmp_path}  ')
    assert paths.home() == str(tmp_path)


def test_a_relative_polyspan_home_is_resolved_against_the_working_directory(monkeypatch, tmp_path):
    (tmp_path / 'rel home').mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('POLYSPAN_HOME', os.path.join('rel home', '..', 'rel home'))
    expected = os.path.realpath(tmp_path / 'rel home')
    assert paths.home() == expected
    assert os.path.isabs(paths.home())
    assert paths.resolve('data/tracking.db') == os.path.join(expected, 'data', 'tracking.db')


def test_paths_derived_from_a_relative_home_land_in_that_folder(tmp_path):
    (tmp_path / 'start' / 'rel home').mkdir(parents=True)
    reported = _derived_paths('rel home', tmp_path / 'start')
    expected = os.path.realpath(tmp_path / 'start' / 'rel home')
    for name, path in reported.items():
        assert os.path.isabs(path), (name, path)
        assert os.path.commonpath([os.path.realpath(path), expected]) == expected, (name, path)


@pytest.mark.xfail(strict=True, reason='issue 32: a relative POLYSPAN_HOME is re-resolved on every call, so a later '
                                        'chdir moves the home (paths fixed at import time stay behind)')
def test_a_relative_home_does_not_move_when_the_working_directory_changes(monkeypatch, tmp_path):
    (tmp_path / 'first' / 'home').mkdir(parents=True)
    (tmp_path / 'second').mkdir()
    monkeypatch.chdir(tmp_path / 'first')
    monkeypatch.setenv('POLYSPAN_HOME', 'home')
    before = paths.home()
    monkeypatch.chdir(tmp_path / 'second')
    assert paths.home() == before
