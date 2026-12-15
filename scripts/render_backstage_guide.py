"""Authoring-only: embed exact reference file contents into the manual SSH guide."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / 'docs/deployment/backstage.md'
MARKER = '<!-- Embedded files follow. -->'
FILES = [
    'backstage/.gitignore', 'backstage/.dockerignore', 'backstage/.yarnrc.yml',
    'backstage/package.json', 'backstage/packages/app/package.json',
    'backstage/packages/backend/package.json', 'backstage/app-config.yaml',
    'backstage/packages/backend/src/index.ts',
    'backstage/packages/backend/src/modules/ldapDirectoryTransforms.ts',
    'backstage/packages/backend/src/modules/oidcUidProvider.ts',
    'backstage/packages/backend/src/modules/adminPolicy.ts',
    'backstage/packages/app/src/App.tsx',
    'backstage/packages/app/src/modules/companySignIn.tsx',
    'backstage/packages/app/src/modules/nav/Sidebar.tsx',
]
FILES += sorted(str(path.relative_to(ROOT)) for path in (ROOT / 'deploy/backstage').iterdir() if path.is_file())
FILES += sorted(str(path.relative_to(ROOT)) for path in (ROOT / 'backstage/.yarn/patches').glob('*.patch'))


def embedded_files():
    result = ''
    for name in FILES:
        suffix = Path(name).suffix
        language = {'.py': 'python', '.ts': 'ts', '.tsx': 'tsx', '.json': 'json', '.yaml': 'json', '.sh': 'bash', '.patch': 'diff'}.get(suffix, 'text')
        if Path(name).name.startswith('Dockerfile'):
            language = 'dockerfile'
        elif Path(name).name == 'backstage-compose':
            language = 'sh'
        contents = (ROOT / name).read_text().rstrip()
        destination = name.removeprefix('backstage/')
        result += f'\n### `{destination}`\n\n```bash\nnano /home/debian/proj/backstage-poc/{destination}\n```\n\n'
        result += f'<!-- source:{name} -->\n```{language}\n{contents}\n```\n'
    return result


if __name__ == '__main__':
    prose = GUIDE.read_text().split(MARKER)[0] + MARKER + '\n'
    GUIDE.write_text(prose + embedded_files())
    print(f'Embedded {len(FILES)} complete files for manual editing')
