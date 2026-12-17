# Análise do `for_record.py` — voz robótica com várias pessoas falando

> Status: **somente diagnóstico**. Nenhum código foi alterado.
> Método: leitura estática do código. As bibliotecas (`discord.py`, `discord-ext-voice-recv`) não estão instaladas neste ambiente e não havia áudio de exemplo, então **nada abaixo foi reproduzido**. Os itens marcam o grau de confiança e o que precisa ser confirmado.

## Como o código funciona hoje

1. `GravadorPersonalizado.write()` roda a cada pacote de ~20 ms (3840 bytes de PCM estéreo 48 kHz) e guarda `{pcm, time.monotonic()}` numa lista por usuário.
2. No `cleanup()`, todos os trechos de todos os usuários vão para uma lista única e são ordenados por timestamp. Cada trecho é posicionado em `inicio = (timestamp - primeiro_instante) * 48000` e **somado** amostra a amostra num buffer de 32 bits. No fim, faz clipping para 16 bits e grava `gravacao.wav`.

A ideia (posicionar pelo tempo e somar) é razoável. O problema está na **origem do timestamp** e na **forma de mixar**.

---

## Causas prováveis, da mais para a menos provável

### 1. O timestamp é o instante da chamada de `write()`, não o instante em que o áudio foi capturado (confiança: alta, causa principal)

Linha 36: `time.monotonic()` é lido quando o callback roda. Esse momento sofre com jitter de rede, com o jitter buffer da lib e com a thread de decodificação, e os pacotes chegam em rajadas. Os pacotes do mesmo usuário deveriam ficar exatamente 960 frames (20 ms) um após o outro, mas na prática ficam a 12 ms, 31 ms, 18 ms etc.

- **Intervalo menor que 20 ms:** o trecho novo se sobrepõe ao anterior **do mesmo falante** e os dois são somados. É o mesmo som somado a si mesmo com atraso de poucos milissegundos, o que gera um filtro de pente. O resultado soa **metálico, robótico ou "debaixo d'água"**.
- **Intervalo maior que 20 ms:** sobra um buraco de silêncio de alguns ms, que soa como **estalos ou picotado**.

Com um falante só, o efeito existe mas é mais leve. Com vários falando, aumenta a carga de CPU e GIL na thread de recepção, o jitter piora e as rajadas ficam maiores. Isso bate com o sintoma relatado.

**Correção conceitual (ainda não aplicada):** não usar o relógio de parede por pacote. Opções:
- usar o timestamp RTP do pacote (`data.packet.timestamp`, em unidades de 48 kHz) ou o número de sequência, que são contínuos e imunes ao jitter;
- ou, por usuário, **concatenar** os PCMs de forma contígua e só inserir silêncio quando a pausa for claramente maior que um pacote (por exemplo, mais de 40–60 ms), usando o relógio só para medir a pausa.

> Confirmar na versão instalada se `VoiceData.packet` expõe `timestamp` e `sequence`.

### 2. Cada usuário não é tratado como uma trilha contínua (confiança: alta, ligada ao item 1)

O comentário da linha 15 diz "receber separadamente o áudio de cada usuário", mas no `cleanup()` os trechos são **misturados numa lista só** e reordenados (linhas 42–61). A separação por usuário se perde antes de montar o áudio. O correto seria montar uma trilha contínua por usuário (item 1) e só depois somar as trilhas. Assim, a sobreposição que sobra é só entre pessoas diferentes, que é o comportamento desejado.

### 3. Soma crua com clipping, sem normalização (confiança: média-alta)

Linhas 108 e 114: as vozes são somadas em volume total e depois cortadas em ±32767. Com 2–4 pessoas falando alto ao mesmo tempo, o pico estoura e o corte gera **distorção áspera**. Isso é diferente do efeito robótico, mas se soma a ele. Soluções possíveis: reduzir o ganho por número de falantes ativos, usar um limiter ou normalizar no final.

### 4. Eco e vazamento do microfone dos participantes (confiança: média, fora do código)

Quem fala sem fone capta a voz dos outros no microfone, e a gravação soma o original com essa cópia atrasada. Isso também soa robótico e reverberado, mesmo com a mixagem perfeita. O código não tem como corrigir isso. Mitigação: pedir fones aos participantes e deixar a supressão de eco/ruído do Discord ligada. Salvar **uma trilha por usuário** (em vez de só o mix) ajuda a diagnosticar e a limpar depois.

### 5. Logs de diagnóstico da lib estão silenciados (confiança: alta, agrava a investigação)

Linha 140: `logging.getLogger("discord.ext.voice_recv.reader").setLevel(logging.WARNING)`, junto com `basicConfig(level=INFO)`. Perda de pacote, erro de decodificação Opus e "corrupted stream" ficam escondidos ou reduzidos, e são justamente os sinais que explicariam o áudio ruim. **Para investigar, vale ligar em DEBUG temporariamente.**

### 6. Pacotes perdidos ou vazios e tratamento de `user is None` (confiança: média, precisa verificar)

- Linha 25: se `user is None` (SSRC ainda não associado a um usuário, que acontece nos primeiros instantes de quem começa a falar), o áudio é **descartado**. Resultado: início das falas cortado.
- Não há tratamento para `data.pcm` vazio ou de tamanho ímpar/não múltiplo de 4. Um trecho assim desalinha os canais L/R (`array("h")` com número ímpar de amostras inverte esquerda e direita dali em diante).
- Não está claro se a lib gera PLC (preenchimento de perda) ou entrega só os pacotes que chegaram. Se não gera, qualquer perda vira buraco.

### 7. Compatibilidade de versão da lib com a criptografia de voz do Discord (confiança: baixa, hipótese)

O Discord vem migrando a voz para criptografia ponta a ponta (protocolo DAVE). `discord-ext-voice-recv` é uma extensão da comunidade e pode não acompanhar isso. Áudio estragado ou decodificação falhando pode vir daí. **Verificar as versões instaladas de `discord.py` e `discord-ext-voice-recv` e as issues do repositório da lib.** Se for isso, nenhuma mudança na mixagem resolve.

---

## Outros problemas encontrados (não causam a voz robótica, mas vão dar problema)

| # | Local | Problema | Impacto |
|---|-------|----------|---------|
| A | `cleanup()` linhas 102–108 e 111–117 | Loops sample a sample em Python puro (~96 mil iterações por segundo por falante) e um gerador para o clipping. | Uma reunião de 1 h com vários falantes pode levar **dezenas de minutos** para finalizar. Isso pode bloquear a thread do bot e o heartbeat do gateway, derrubando a conexão. Precisa de `numpy` ou `audioop`/`array` em bloco. |
| B | `cleanup()` linhas 86–88 | O buffer de mix inteiro (int32) e todos os PCMs ficam na RAM. | ~1,4 GB só no mix para 1 h, mais ~690 MB por falante. Se o bot cair, **tudo se perde**. Ideal: gravar em disco por trilha, em streaming. |
| C | `/parar` (linha 197) | O `disconnect()` provavelmente dispara o `cleanup()` pesado antes do `send_message`. | A interação do Discord expira em 3 s ("o aplicativo não respondeu"). Usar `defer()` e rodar o processamento fora do loop (`run_in_executor`). Confirmar se `disconnect()` chama `cleanup()` ou se é preciso chamar `vc.stop_listening()`. |
| D | Linha 126 | O arquivo é sempre `gravacao.wav`. | Cada gravação **sobrescreve** a anterior. Usar nome com data/hora e pasta própria. |
| E | Estado global | Não há controle por servidor nem checagem de "já está gravando". | Um segundo `/gravar` tenta reconectar e falha com erro genérico. |
| F | Linha 143 | Caminho fixo `libopus-0.x64.dll`. | Só funciona no Windows. No Linux/macOS dá erro ao iniciar. O `discord.py` atual costuma carregar o Opus sozinho; vale checar. |
| G | `/gravar` | O arquivo gerado fica só no disco da máquina do bot. | Nada é enviado ao Discord nem a outro destino, o que pode ser esperado ou não. |
| H | Linha 13 | `os.getenv("Meu_token")` sem validação. | Se o `.env` faltar, `bot.run(None)` dá um erro pouco claro. |

---

## Plano de verificação sugerido (antes de mexer no código)

1. **Confirmar a hipótese 1 com medição:** logar, por usuário, a diferença entre `timestamp` consecutivos. Se ela oscilar bastante em torno de 20 ms (por exemplo 5–40 ms) em vez de ficar fixa, a causa está confirmada.
2. **Testar com um falante só**, depois com dois. Se a voz solo já tem um leve efeito metálico, é o item 1. Se só piora ao sobrepor, olhar também os itens 3 e 4.
3. **Salvar um `.wav` por usuário** (sem mix) e ouvir cada um. Se as trilhas individuais estiverem limpas, o problema é de mixagem. Se já estiverem robóticas, é recepção/decodificação (itens 5, 6, 7).
4. **Ligar o logger `voice_recv` em DEBUG** durante um teste e procurar perda de pacote ou erro de decodificação.
5. **Anotar as versões** de `discord.py` e `discord-ext-voice-recv` e checar as issues da lib.

## Ordem de correção recomendada (quando você autorizar)

1. Trilha contínua por usuário, posicionada por RTP/sequência ou concatenação (itens 1 e 2).
2. Mixagem com `numpy` e controle de ganho/limiter (itens 3 e A).
3. Gravar em disco em streaming, uma trilha por usuário (item B).
4. `defer()` no `/parar` e processamento fora do loop de eventos (item C).
5. Nome de arquivo único, estado por servidor e carregamento portável do Opus (itens D, E, F).

---

## Reprodução (simulação) — resultados

Ambiente isolado em `/tmp/claude-1002/s/613828568465/scratchpad/venv` (fora do projeto): `discord.py 2.7.1`, `discord-ext-voice-recv 0.5.2a179`, `numpy`, `scipy`. Scripts: `.../scratchpad/repro.py` e `.../scratchpad/overlap.py`.

**Limite:** não há conexão real ao Discord. A simulação injeta pacotes de 20 ms em `write()` da classe **real** do `for_record.py` (extraída por AST, com o relógio controlado) e compara com a mixagem ideal. Isso prova o defeito da lógica; não prova que ele é a única causa na chamada real.

### Posicionamento dos pacotes (item 1)
Pacotes de 20 ms posicionados pelo instante de chegada, com jitter gaussiano:

| Jitter | Pacotes sobrepostos ao anterior | Pacotes com buraco |
|---|---|---|
| 0 ms | 2 % | 2 % |
| 1 ms | 50 % (~1,1 ms) | 49 % |
| 3 ms | 48 % (~3,4 ms) | 52 % |
| 8 ms | 52 % (~8,4 ms) | 48 % |

Com **apenas 1 ms de jitter**, metade dos pacotes se sobrepõe ao anterior do mesmo falante e a outra metade deixa um buraco. Isso confirma o mecanismo de filtro de pente (voz robótica) e de estalos descrito no item 1.

### Mixagem completa vs. ideal (SNR; maior = mais fiel)
| Cenário | SNR |
|---|---|
| 1 falante, sem jitter | 29,2 dB |
| 1 falante, jitter 3 ms | −2,7 dB |
| 1 falante, jitter 8 ms | −2,9 dB |
| 3 falantes, sem jitter | 27,4 dB |
| 3 falantes, jitter 3 ms | −2,8 dB |
| 3 falantes, jitter 8 ms + rajadas | −2,4 dB |

Sem jitter o código funciona. Com jitter pequeno a saída diverge muito do ideal. Ressalva: o SNR sozinho exagera, porque deslocamentos de fase também o derrubam. O número que sustenta a conclusão é a tabela de sobreposição acima.

### O que a biblioteca instalada confirma
- `data.packet.timestamp` e `data.packet.sequence` (RTP, 48 kHz) **existem** em `VoiceData.packet`. O item 1 pode ser corrigido sem trocar de biblioteca.
- A lib já ordena os pacotes (JitterBuffer) e **gera pacotes de recuperação (FEC/PLC)** quando há perda. Logo, o item 6 sobre perda é menos grave do que supus, mas `user is None` continua descartando áudio.
- `sink.cleanup()` é chamado pelo próprio reader quando a escuta para (`reader.py`, linha ~116). Por isso o `cleanup()` pesado roda no encerramento da conexão (item C continua valendo).
- Itens 3, 4 e 7 (clipping, eco, DAVE) **não foram testados**; seguem como hipóteses.

### Ainda não verificado
Gravação real com pessoas reais. O próximo passo mais útil é logar `packet.timestamp` e `packet.sequence` junto do tempo de chegada em uma reunião de teste, para comparar com o resultado da simulação.

---

## Correção aplicada (não commitada)

Alteração mínima em `for_record.py`, só em `GravadorPersonalizado`:
- `__init__`: novo dicionário `self.referencias` (instante e timestamp RTP do primeiro pacote de cada usuário).
- `write()`: o `"timestamp"` do trecho deixou de ser `time.monotonic()` do pacote. Agora é `instante do primeiro pacote do usuário + (RTP atual − RTP inicial) / 48000`, com máscara de 32 bits para o estouro do contador RTP.
- `cleanup()` e o resto do arquivo **não foram alterados**. Itens 3, 4, 5, 6, 7 e A–H continuam como estão, a pedido.

Re-simulação (mesmo script, pacotes com timestamp RTP): com 1 falante, o SNR ficou em 29,2 dB com qualquer jitter (antes −2,7 dB), ou seja, a voz de cada pessoa ficou contínua. Com 3 falantes e jitter, o SNR contra o "ideal" continua baixo (~1–4 dB) porque cada falante é alinhado aos outros pelo instante do seu primeiro pacote, que tem jitter de poucos ms. Isso é um desalinhamento fixo de milissegundos entre pessoas diferentes, sem sobreposição do mesmo falante consigo mesmo; não deve soar robótico. Falta confirmar numa chamada real.

---

## Correções dos demais itens (não commitadas)

| Item | Situação |
|---|---|
| 3 (clipping) | **Corrigido.** A mixagem calcula o pico em uma primeira passada e só reduz o volume (ganho) se passar de 32767. |
| 4 (eco) | Não é código. Orientar o uso de fones. As trilhas por usuário (`usuario_<id>.pcm`) agora ficam salvas e permitem ouvir cada voz isolada. |
| 5 (logger) | **Mantido** como estava, é escolha de diagnóstico. Ligar em DEBUG só ao investigar. |
| 6 (`user is None`, PCM ímpar) | **Corrigido.** Sem usuário identificado, usa o `ssrc` do pacote em vez de descartar. O PCM é cortado para múltiplo de 4 bytes e trechos vazios são ignorados. Efeito colateral: quem começa sem identificação pode aparecer como uma trilha a mais (o `ssrc`) em "Participantes gravados". |
| 7 (DAVE) | Não é código desta correção. Continua dependendo da versão da biblioteca. |
| A (loops lentos) | **Corrigido** com `numpy` (nova dependência: `pip install numpy`). |
| B (RAM / perda se cair) | **Corrigido.** O áudio de cada usuário vai direto para `usuario_<id>.pcm` em disco e a mixagem final é feita em blocos de 1 minuto. |
| C (`/parar` estourando 3 s) | **Era um engano da análise anterior.** Na biblioteca instalada, o `cleanup()` roda em uma thread própria (`audioreader-stopper`), fora do loop do bot. Nada a corrigir no comando. Foi acrescentada uma trava para o `cleanup()` rodar uma vez só, pois a biblioteca o chama de novo ao descartar o objeto. |
| D (arquivo sobrescrito) | **Corrigido.** Cada gravação vai para `gravacoes/AAAA-MM-DD_HH-MM-SS/gravacao.wav`. A pasta `gravacoes/` foi para o `.gitignore`. |
| E (segunda gravação) | **Corrigido.** `/gravar` avisa se o bot já está na chamada. |
| F (DLL do Opus) | **Corrigido.** A DLL só é carregada se o arquivo existir; nos outros sistemas o `discord.py` usa o Opus do sistema. |
| G (arquivo só no disco) | Sem alteração, depende de decisão do time. |
| H (token ausente) | **Corrigido.** Mensagem clara se `Meu_token` não estiver no `.env`. |

Testes (simulação, mesmo método da análise): reunião de 130 s com 3 falantes (3 blocos), sinal alto (pico limitado a 32767), `user None` e PCM de tamanho ímpar, e 1 falante com jitter de 8 ms (SNR 32,7 dB). Não testado em chamada real.
