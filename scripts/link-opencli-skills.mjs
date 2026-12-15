import { accessSync, mkdirSync, realpathSync, symlinkSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';

for (const name of ['opencli-usage', 'opencli-browser', 'video-research']) {
  const local = name === 'video-research';
  const source = resolve(local ? '.claude/skills' : 'node_modules/@jackwener/opencli/skills', name);
  accessSync(join(source, 'SKILL.md'));
  for (const root of local ? ['.agents/skills'] : ['.claude/skills', '.agents/skills']) {
    mkdirSync(root, { recursive: true });
    const target = join(root, name);
    try {
      if (process.platform === 'win32') {
        symlinkSync(source, target, 'junction');
      } else {
        symlinkSync(relative(root, source), target, 'dir');
      }
    } catch (error) {
      if (error.code !== 'EEXIST' || realpathSync(target) !== realpathSync(source)) throw error;
    }
  }
}
