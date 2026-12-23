from pathlib import Path
import shutil, fnmatch
root=Path('.').resolve(); upload=root/'github_upload'; stage=upload/'XingTu'
if upload.exists(): shutil.rmtree(upload)
stage.mkdir(parents=True)
files=['README.md','LICENSE','THIRD_PARTY_NOTICES.md','CHANGELOG.md','CONTRIBUTING.md','使用说明.txt','run_xingtu.py','.gitignore','.gitattributes']
for f in files:
    p=root/f
    if not p.is_file(): print('MISSING top',f); continue
    shutil.copyfile(p, stage/f)
def ignore(dirpath, names):
    bad=set()
    for n in names:
        if n in ('__pycache__','.pytest_cache','.mypy_cache'): bad.add(n)
        if n.startswith('_tmp_'): bad.add(n)
    return bad
# full dirs with exclusions
shutil.copytree(root/'xingtu', stage/'xingtu', ignore=ignore)
shutil.copytree(root/'packaging', stage/'packaging', ignore=ignore)
shutil.copytree(root/'assets', stage/'assets', ignore=ignore)
# shell_ext curated
se=stage/'shell_ext'; se.mkdir()
for name in ('README.md','build.ps1','install_admin.ps1','register.py','XingTu.ShellExt.dll'):
    shutil.copyfile(root/'shell_ext'/name, se/name)
shutil.copytree(root/'shell_ext'/'src', se/'src', ignore=ignore)
# tools curated
tools=stage/'tools'; tools.mkdir()
skip_tools={'inno','_shot1.py'}
for p in sorted((root/'tools').iterdir()):
    if p.name in skip_tools or p.name=='__pycache__' or p.is_dir(): continue
    if p.is_file(): shutil.copyfile(p, tools/p.name)
# tests curated
tests=stage/'tests'; tests.mkdir()
def ignore_tests(dirpath, names):
    d=Path(dirpath); bad=set()
    for n in names:
        rel=(d/n).relative_to(root).as_posix()
        if n in ('__pycache__','_all.log') or n.startswith('_tmp_'): bad.add(n)
        if rel.startswith('tests/fixtures/editor'): bad.add(n)
        if rel.startswith('tests/fixtures/animation/') and n.startswith('_'): bad.add(n)
        if n.endswith('_out.txt'): bad.add(n)
    return bad
for p in sorted((root/'tests').iterdir()):
    if p.is_dir():
        if p.name.startswith('_tmp_'): continue
        shutil.copytree(p, tests/p.name, ignore=ignore_tests)
    elif p.is_file():
        if p.name=='_all.log' or p.name.startswith('_tmp_'): continue
        shutil.copyfile(p, tests/p.name)
# docs curated
docs=stage/'docs'; docs.mkdir()
for name in ('ARCHITECTURE.md','REQUIREMENTS.md','TESTING.md'): shutil.copyfile(root/'docs'/name, docs/name)
shutil.copytree(root/'docs'/'screenshots', docs/'screenshots', ignore=ignore)
# licenses
shutil.copytree(root/'licenses', stage/'licenses', ignore=ignore)
print('staged files:', sum(1 for p in stage.rglob('*') if p.is_file()), 'size MB:', round(sum(p.stat().st_size for p in stage.rglob('*') if p.is_file())/1e6,2))
