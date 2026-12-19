/**
 * Thin DeepSeek Harness Host plugin for LaTeXPDFrebuild (latexpdfrebuild).
 *
 * It owns no conversion logic: every tool shells out to the standalone
 * Python package's CLI.  Only LaTeX-generated born-digital PDFs are accepted
 * by the engine; other PDFs are rejected.
 */
import { spawn } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineTool } from '@deepseek-ai/dsh-tools'

export const inject = ['tools']

const HERE = path.dirname(fileURLToPath(import.meta.url))
const REPO_ROOT = path.resolve(HERE, '..')
const LOCAL_SRC = path.join(REPO_ROOT, 'src')

function runEngine(python, args, signal) {
  return new Promise((resolve, reject) => {
    const env = {
      ...process.env,
      PYTHONIOENCODING: 'utf-8',
      PYTHONUTF8: '1',
      PYTHONPATH: LOCAL_SRC + (process.env.PYTHONPATH ? path.delimiter + process.env.PYTHONPATH : ''),
    }
    let child
    try {
      child = spawn(python, ['-X', 'utf8', '-m', 'latexpdfrebuild', ...args], {
        env,
        windowsHide: true,
        stdio: ['ignore', 'pipe', 'pipe'],
      })
    } catch (err) {
      reject(new Error(`latexpdfrebuild: cannot start ${python}: ${err.message}`))
      return
    }
    let stdout = ''
    let stderr = ''
    child.stdout.setEncoding('utf8')
    child.stderr.setEncoding('utf8')
    child.stdout.on('data', (chunk) => { stdout += chunk })
    child.stderr.on('data', (chunk) => { stderr += chunk })
    child.on('error', (err) => reject(new Error(`latexpdfrebuild: ${err.message}. Is Python available as "${python}"?`)))
    child.on('close', (code, sig) => {
      resolve({ code, signal: sig, stdout, stderr })
    })
    if (signal) {
      if (signal.aborted) child.kill()
      signal.addEventListener('abort', () => child.kill(), { once: true })
    }
  })
}

async function engineText(python, args, signal) {
  const r = await runEngine(python, args, signal)
  const text = [r.stdout.trim(), r.stderr.trim()].filter(Boolean).join('\n')
  if (r.code !== 0) {
      throw new Error(text || `latexpdfrebuild exited with code ${r.code}`)
  }
  return text
}

const textOutput = {
  schema: { type: 'string' },
  render: (_args, value) => [{ type: 'text', text: String(value) }],
}

export function apply(ctx, config = {}) {
  const python = (config && typeof config.python === 'string' && config.python.trim()) || 'python'

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'latexpdfrebuild_inspect',
    description:
      'Inspect a PDF for latexpdfrebuild: reports producer/creator, page count and whether it is a ' +
      'LaTeX-generated born-digital PDF. Rejects non-LaTeX PDFs; this converter is not a general ' +
      'PDF/OCR tool.',
    parameters: {
      pdf: { type: 'string', required: true, description: 'Path to the PDF to inspect.' },
    },
    output: textOutput,
    timeoutMs: 120000,
    async execute(args, exec) {
      return engineText(python, ['inspect', '--json', args.pdf], exec.signal)
    },
  })))

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'latexpdfrebuild_convert',
    description:
      'Convert a LaTeX-generated born-digital PDF (or a directory of them) to a compilable .tex, ' +
      'readable Markdown with $...$ math, a .report.json and a recompiled .verify.pdf. Only LaTeX ' +
      'engine PDFs are supported. Verification is mandatory unless tolerance is very large; a ' +
      'failed roundtrip exits non-zero and reports page-level differences.',
    parameters: {
      input: { type: 'string', required: true, description: 'PDF file or directory path.' },
      outDir: { type: 'string', description: 'Output directory (default: <input stem>_latexpdfrebuild beside the PDF).' },
      name: { type: 'string', description: 'Output file stem (single-file input only).' },
      tolerance: { type: 'number', description: 'Roundtrip displacement tolerance in TeX points (default 1.75).' },
      engine: { type: 'string', enum: ['pdflatex', 'xelatex', 'lualatex'], description: 'Override the TeX engine.' },
    },
    output: textOutput,
    timeoutMs: 1800000,
    isConcurrencySafe: () => false,
    async execute(args, exec) {
      const cli = ['convert', args.input]
      if (args.outDir) cli.push('--out', args.outDir)
      if (args.name) cli.push('--name', args.name)
      if (args.tolerance !== undefined) cli.push('--tolerance', String(args.tolerance))
      if (args.engine) cli.push('--engine', args.engine)
      return engineText(python, cli, exec.signal)
    },
  })))

  ctx.effect(() => ctx.tools.register(defineTool({
    name: 'latexpdfrebuild_verify',
    description:
      'Compare an original LaTeX-generated PDF with a rebuilt PDF produced by latexpdfrebuild: page ' +
      'size/count, glyph character/font/size/baseline positions and rules. Returns a JSON summary.',
    parameters: {
      original: { type: 'string', required: true, description: 'Original PDF path.' },
      rebuilt: { type: 'string', required: true, description: 'Rebuilt PDF path (e.g. *.verify.pdf).' },
      tolerance: { type: 'number', description: 'Displacement tolerance in TeX points (default 1.75).' },
    },
    output: textOutput,
    timeoutMs: 300000,
    isConcurrencySafe: () => true,
    async execute(args, exec) {
      const cli = ['verify', args.original, args.rebuilt]
      if (args.tolerance !== undefined) cli.push('--tolerance', String(args.tolerance))
      return engineText(python, cli, exec.signal)
    },
  })))
}
