import { after, before, beforeEach, describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  preprocessArgv,
  parseCliArgs,
  printModelList,
  printAiHelp,
  printHelp,
  printThreadId,
} from '../src/cli.js';
import { AimError } from '../src/errors.js';

describe('cli (CLI interface and argument parsing)', () => {
  it('preprocessArgv expands consecutive prompt arguments into separate --prompt', () => {
    const { cleanedArgv } = preprocessArgv([
      '--parallel',
      '--prompt',
      'question A',
      'question B',
      '-m',
      'gpt-4o',
    ]);
    assert.deepEqual(cleanedArgv, [
      '--parallel',
      '--prompt',
      'question A',
      '--prompt',
      'question B',
      '-m',
      'gpt-4o',
    ]);
  });

  it('parseCliArgs parses prompt, model, flags and positionals', () => {
    const opts = parseCliArgs([
      'extra',
      'words',
      '-m',
      'claude-sonnet',
      '--prompt',
      'first prompt',
      '-p',
      'second prompt',
    ]);

    assert.equal(opts.model, 'claude-sonnet');
    assert.deepEqual(opts.prompt, ['first prompt', 'second prompt']);
    assert.deepEqual(opts.positionals, ['extra', 'words']);
  });

  it('parseCliArgs parses --parallel, --jobs, --format and --trace-tool', () => {
    const opts = parseCliArgs([
      '--parallel',
      '--jobs',
      '8',
      '--format',
      'json',
      '--trace-tool',
      'custom-tool',
      '--prompt',
      'prompt A',
      'prompt B',
    ]);

    assert.equal(opts.parallel, true);
    assert.equal(opts.jobs, 8);
    assert.equal(opts.format, 'json');
    assert.equal(opts['trace-tool'], 'custom-tool');
    assert.deepEqual(opts.prompt, ['prompt A', 'prompt B']);
  });

  it('parseCliArgs parses an explicit --session-id for single execution', () => {
    const opts = parseCliArgs(['--session-id', 'session-123', '--prompt', 'hello']);
    assert.equal(opts['session-id'], 'session-123');
    assert.equal(opts.parallel, false);
  });

  it('parseCliArgs keeps --thread-id as a session-id alias', () => {
    const opts = parseCliArgs(['--thread-id', 'thread-123', '--prompt', 'hello']);
    assert.equal(opts['thread-id'], 'thread-123');
  });

  it('parseCliArgs throws error when --jobs is used without --parallel', () => {
    assert.throws(
      () => parseCliArgs(['--jobs', '4', '--prompt', 'hello']),
      (err: unknown) => {
        return err instanceof AimError && err.message.includes('--jobs は --parallel と一緒に指定してください');
      }
    );
  });

  it('parseCliArgs rejects --thread-id with --parallel', () => {
    assert.throws(
      () => parseCliArgs(['--parallel', '--thread-id', 'thread-123', '--prompt', 'hello']),
      (err: unknown) => {
        return (
          err instanceof AimError &&
          err.message.includes('--thread-id は --parallel と一緒に指定できません')
        );
      }
    );
  });

  it('parseCliArgs rejects both session ID option names together', () => {
    assert.throws(
      () =>
        parseCliArgs([
          '--session-id',
          'session-123',
          '--thread-id',
          'thread-123',
          '--prompt',
          'hello',
        ]),
      (err: unknown) =>
        err instanceof AimError && err.message.includes('同時に指定できません')
    );
  });

  it('parseCliArgs throws error when --jobs is out of range', () => {
    assert.throws(
      () => parseCliArgs(['--parallel', '--jobs', '0', '--prompt', 'hello']),
      (err: unknown) => {
        return err instanceof AimError && err.message.includes('1〜10 の範囲');
      }
    );
    assert.throws(
      () => parseCliArgs(['--parallel', '--jobs', '11', '--prompt', 'hello']),
      (err: unknown) => {
        return err instanceof AimError && err.message.includes('1〜10 の範囲');
      }
    );
  });

  it('parseCliArgs throws error when --format is invalid', () => {
    assert.throws(
      () => parseCliArgs(['--format', 'yaml', '--prompt', 'hello']),
      (err: unknown) => {
        return err instanceof AimError && err.message.includes("'markdown' または 'json'");
      }
    );
  });

  it('parseCliArgs rejects unknown options', () => {
    for (const argv of [
      ['--web', '--prompt', 'hello'],
      ['--prompt', 'hello', '--web'],
      ['--web=on', '--prompt', 'hello'],
      ['-x', '--prompt', 'hello'],
      ['--toString', '--prompt', 'hello'],
      ['- 位置引数の箇条書き'],
    ]) {
      assert.throws(
        () => parseCliArgs(argv),
        (err: unknown) => err instanceof AimError && err.message.includes('知らないオプションです'),
        argv.join(' ')
      );
    }
  });

  it('parseCliArgs accepts prompts starting with a hyphen', () => {
    assert.deepEqual(parseCliArgs(['--prompt', '- 項目A\n- 項目B', '-m', 'x']).prompt, [
      '- 項目A\n- 項目B',
    ]);
    assert.deepEqual(parseCliArgs(['-p', '--- 区切り線']).prompt, ['--- 区切り線']);
    assert.deepEqual(parseCliArgs(['--prompt=--web']).prompt, ['--web']);

    const opts = parseCliArgs(['--prompt', '- A', '- B', '-5 + 3 は？', '--parallel']);
    assert.deepEqual(opts.prompt, ['- A', '- B', '-5 + 3 は？']);
    assert.equal(opts.parallel, true);
  });

  it('parseCliArgs treats everything after -- as positionals', () => {
    const opts = parseCliArgs(['-m', 'x', '--', '- 項目', '--prompt', 'a', 'b']);
    assert.deepEqual(opts.positionals, ['- 項目', '--prompt', 'a', 'b']);
    assert.equal(opts.prompt, undefined);
  });

  it('parseCliArgs rejects value options without a value', () => {
    for (const name of [
      '--prompt',
      '-p',
      '--model',
      '-m',
      '--jobs',
      '--format',
      '--trace-tool',
      '--session-id',
      '--thread-id',
      '--full-content-names',
    ]) {
      for (const argv of [[name], [name, '--parallel'], [name, '--web']]) {
        assert.throws(
          () => parseCliArgs(argv),
          (err: unknown) =>
            err instanceof AimError && err.message.includes(`${name} の値がありません`),
          argv.join(' ')
        );
      }
    }
  });

  it('parseCliArgs rejects a value given to a boolean option', () => {
    assert.throws(
      () => parseCliArgs(['--no-expand=false', '--prompt', 'hello']),
      (err: unknown) => err instanceof AimError && err.message.includes('値は指定できません')
    );
  });

  it('parseCliArgs parses --no-expand', () => {
    assert.equal(parseCliArgs(['--no-expand'])['no-expand'], true);
    assert.equal(parseCliArgs(['--prompt', 'hello'])['no-expand'], false);
  });

  it('parseCliArgs recognizes --ai-help and --list-models', () => {
    const opts = parseCliArgs(['--ai-help', '--list-models', '--cost']);
    assert.equal(opts['ai-help'], true);
    assert.equal(opts['list-models'], true);
    assert.equal(opts.cost, true);
  });

  it('printModelList prints formatted model list', () => {
    const lines: string[] = [];
    const origLog = console.log;
    console.log = (...args: unknown[]) => lines.push(args.join(' '));
    try {
      printModelList('gpt-4o', {
        'gpt-4o': { provider: 'openai', id: 'gpt-4o', enable: true },
        'claude-3-5': { provider: 'anthropic', id: 'claude-3-5-sonnet', enable: true },
        disabled: { provider: 'google', id: 'gemini', enable: false },
      });
      const output = lines.join('\n');
      assert(output.includes('gpt-4o'));
      assert(output.includes('(default)'));
      assert(output.includes('claude-3-5'));
      assert(!output.includes('disabled'));
    } finally {
      console.log = origLog;
    }
  });

  it('printAiHelp prints default model and descriptions', () => {
    const lines: string[] = [];
    const origLog = console.log;
    console.log = (...args: unknown[]) => lines.push(args.join(' '));
    try {
      printAiHelp('gpt-4o', {
        'gpt-4o': {
          provider: 'openai',
          id: 'gpt-4o',
          description: 'High intelligence flagship',
          enable: true,
        },
      });
      const output = lines.join('\n');
      assert(output.includes('デフォルトモデル: gpt-4o'));
      assert(output.includes('High intelligence flagship'));
    } finally {
      console.log = origLog;
    }
  });

  it('printHelp includes session ID options and execution options', () => {
    const lines: string[] = [];
    const origLog = console.log;
    console.log = (...args: unknown[]) => lines.push(args.join(' '));
    try {
      printHelp();
      const output = lines.join('\n');
      assert(output.includes('--parallel'));
      assert(output.includes('--jobs'));
      assert(output.includes('--format'));
      assert(output.includes('--trace-tool'));
      assert(output.includes('--session-id'));
      assert(output.includes('--thread-id'));
      assert(output.includes('--full-content-names'));
      assert(output.includes('--no-expand'));
    } finally {
      console.log = origLog;
    }
  });

  it('printThreadId writes the resolved ID to stderr', () => {
    const lines: string[] = [];
    const origError = console.error;
    console.error = (...args: unknown[]) => lines.push(args.join(' '));
    try {
      printThreadId('thread-xyz');
      assert.deepEqual(lines, ['session_id: thread-xyz']);
    } finally {
      console.error = origError;
    }
  });
});

/**
 * CLI を子プロセスで動かし、偽の Ollama サーバーに届いたプロンプトを確かめる。
 * models.json と logs/ はパッケージ直下に固定なので、src/ を一時フォルダへ写して動かす。
 */
describe('cli (sent prompt)', () => {
  const packageRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
  let tmpDir: string;
  let workDir: string;
  let server: http.Server;
  let received: string[];

  before(async () => {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'aim2-cli-'));
    fs.cpSync(path.join(packageRoot, 'src'), path.join(tmpDir, 'src'), { recursive: true });
    fs.copyFileSync(path.join(packageRoot, 'package.json'), path.join(tmpDir, 'package.json'));
    fs.symlinkSync(
      path.join(packageRoot, 'node_modules'),
      path.join(tmpDir, 'node_modules'),
      'junction'
    );
    fs.writeFileSync(
      path.join(tmpDir, 'models.json'),
      JSON.stringify({
        default: 'fake',
        models: { fake: { enable: true, provider: 'ollama', id: 'fake', description: 'fake' } },
      })
    );
    workDir = path.join(tmpDir, 'work');
    fs.mkdirSync(path.join(workDir, 'src'), { recursive: true });
    fs.writeFileSync(path.join(workDir, 'src', 'foo.py'), 'FILE_BODY = 1\n');

    server = http.createServer((req, res) => {
      let raw = '';
      req.setEncoding('utf-8');
      req.on('data', (chunk) => (raw += chunk));
      req.on('end', () => {
        const body = JSON.parse(raw);
        received.push(body.input.at(-1).content[0].text);
        res.setHeader('content-type', 'application/json');
        res.end(
          JSON.stringify({
            id: 'resp_1',
            created_at: 0,
            model: 'fake',
            output: [
              {
                type: 'message',
                role: 'assistant',
                id: 'msg_1',
                content: [{ type: 'output_text', text: 'ok', annotations: [] }],
              },
            ],
            usage: { input_tokens: 1, output_tokens: 1 },
          })
        );
      });
    });
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  });

  beforeEach(() => {
    received = [];
  });

  after(() => {
    server.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });

  function runCli(args: string[], stdin = ''): Promise<{ code: number | null; stderr: string }> {
    return new Promise((resolve, reject) => {
      const child = spawn(
        process.execPath,
        ['--import', import.meta.resolve('tsx'), path.join(tmpDir, 'src', 'cli.ts'), ...args],
        {
          cwd: workDir,
          env: {
            ...process.env,
            OLLAMA_BASE_URL: `http://127.0.0.1:${(server.address() as AddressInfo).port}/v1`,
          },
          stdio: ['pipe', 'ignore', 'pipe'],
        }
      );
      let stderr = '';
      child.stderr.setEncoding('utf-8');
      child.stderr.on('data', (chunk) => (stderr += chunk));
      // 引数エラーで先に終わると、標準入力への書き込みが EPIPE になる
      child.stdin.on('error', () => {});
      child.on('error', reject);
      child.on('close', (code) => resolve({ code, stderr }));
      child.stdin.end(stdin);
    });
  }

  const body = '- @src/foo.py を直して\n- @src/missing.py と @"閉じない引用符 も残す';

  it('--no-expand sends stdin as written', async () => {
    const { code, stderr } = await runCli(['--no-expand'], body);
    assert.equal(code, 0, stderr);
    assert.deepEqual(received, [body]);
  });

  it('stdin is expanded without --no-expand', async () => {
    const { code, stderr } = await runCli([], '@src/foo.py を直して');
    assert.equal(code, 0, stderr);
    assert.equal(received.length, 1);
    assert(received[0].includes('FILE_BODY = 1'));
  });

  it('--no-expand applies to --prompt and positionals', async () => {
    for (const args of [
      ['--no-expand', '--prompt', body],
      ['--no-expand', '--', body],
    ]) {
      received = [];
      const { code, stderr } = await runCli(args);
      assert.equal(code, 0, stderr);
      assert.deepEqual(received, [body]);
    }
  });

  it('--no-expand applies to every --parallel job', async () => {
    const { code, stderr } = await runCli(['--parallel', '--no-expand', '--prompt', body, '@src/foo.py']);
    assert.equal(code, 0, stderr);
    assert.deepEqual(received.sort(), [body, '@src/foo.py'].sort());
  });

  it('an unknown option exits with 1 without calling the model', async () => {
    const { code, stderr } = await runCli(['--web'], 'hello');
    assert.equal(code, 1);
    assert.match(stderr, /知らないオプションです: --web/);
    assert.deepEqual(received, []);
  });
});
