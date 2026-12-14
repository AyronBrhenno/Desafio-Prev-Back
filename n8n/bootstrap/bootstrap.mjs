// Instala apenas workflows desta funcionalidade. Nenhum segredo é escrito no repositório.
import fs from 'node:fs';
import crypto from 'node:crypto';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
const pasta = '/workflows/ai';
const arquivos = fs.readdirSync(pasta).filter(n => n.endsWith('.json')).sort();
const conteudo = arquivos.map(n => fs.readFileSync(`${pasta}/${n}`, 'utf8'));
const chave = process.env.MTPREV_OPENAI_KEY || '';
const hash = crypto.createHash('sha256').update(conteudo.join('') + chave).digest('hex');
const marcador = '/home/node/.n8n/mtprev-ai-bootstrap.sha256';
if (fs.existsSync(marcador) && fs.readFileSync(marcador, 'utf8') === hash) {
  console.log('MTPREV.AI: workflows já instalados.');
} else {
  function executar(args, sensivel = false) {
    const r = spawnSync('n8n', args, { encoding: 'utf8', env: process.env, maxBuffer: 8 * 1024 * 1024 });
    const saida = `${r.stderr ?? ''}\n${r.stdout ?? ''}`;
    if (r.status === 0 && !(sensivel && /An error occurred while importing credentials|Skipped 1 credential/.test(saida))) return;

    if (sensivel) {
      const motivo = /Failed to find owner|personal project/i.test(saida)
        ? 'O proprietário do n8n precisa ter um projeto pessoal.'
        : `Resultado do CLI: ${r.error?.code ?? r.signal ?? r.status}.`;
      throw new Error(`Falha ao importar a credencial do modelo. ${motivo}`);
    }

    throw new Error(`${args[0]} falhou. ${saida.trim().slice(-3000)}`);
  }
  if (chave) {
    const pastaTemporaria = fs.mkdtempSync(path.join(os.tmpdir(), 'mtprev-ai-'));
    const temporario = path.join(pastaTemporaria, 'credentials.json');
    try {
      fs.writeFileSync(temporario, JSON.stringify([{ id: 'mtprevAiOpenAi', name: 'MTPREV.AI OpenAI', type: 'openAiApi', data: { apiKey: chave } }]), { mode: 0o600 });
      executar(['import:credentials', `--input=${temporario}`], true);
    } finally {
      fs.rmSync(pastaTemporaria, { recursive: true, force: true });
    }
  }
  executar(['import:workflow', '--separate', `--input=${pasta}`]);
  for (const texto of conteudo) executar(['publish:workflow', `--id=${JSON.parse(texto).id}`]);
  fs.writeFileSync(marcador, hash, { mode: 0o600 });
  console.log(`MTPREV.AI: ${arquivos.length} workflows importados e publicados.`);
}
