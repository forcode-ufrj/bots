import discord
from discord.ext import commands, tasks
import asyncio
import os
import json
import random
from datetime import datetime, timedelta, time
from zoneinfo import ZoneInfo # fuso horário (no Windows precisa de: pip install tzdata)
from dotenv import load_dotenv

load_dotenv()  # carrega as variáveis de ambiente do arquivo .env

# 
# CONFIGURAÇÕES (depois mexer aqui pra adaptar ao servidor da nossa equipe for_code)
# 

NOME_CANAL_BOAS_VINDAS = '👋・𝖻𝖾𝗆-𝗏𝗂𝗇𝖽𝗈𝗌'   # canal onde o bot recebe os novatos
NOME_CARGO_INICIAL = 'Membro'           # cargo que todo mundo ganha ao entrar
FUSO = ZoneInfo('America/Sao_Paulo')     # horário de Brasília
ARQUIVO_DADOS = 'dados.json'             # onde o bot guarda eventos
CARGO_AVISO_REUNIAO = 'Diretoria de Projetos'
CANAL_AVISO_REUNIAO = '⚠️・𝖺𝗏𝗂𝗌𝗈𝗌'
CANAL_RELATORIO_REUNIAO = '📄・𝖺𝗍𝖺𝗌'
CATEGORIA_AVISO_REUNIAO = 'Sala de Reuniões | Projetos'
TEMPO_MINIMO_PRESENCA = 10

# configuração das intents (pra ele conseguir ler mensagens, comandos e ver quem entra no servidor)
intents = discord.Intents.all()

# inicializar o bot
bot = commands.Bot(command_prefix='!', intents=intents)


# ------------------------------------------------------------
# DADOS (guardados em arquivo json pra não perder quando o bot reiniciar)
# ------------------------------------------------------------
if os.path.exists(ARQUIVO_DADOS): # se o arquivo já existe, carrega o que tinha salvo
    with open(ARQUIVO_DADOS, 'r', encoding='utf-8') as arquivo:
        dados = json.load(arquivo)
else: # senão começa do zero
    dados = {'eventos': []}
    presencas_reuniao = {}
    reuniao_ativa = False



# ------------------------------------------------------------
# FUNÇÕES AUXILIARES (só as que são reaproveitadas em vários lugares)
# ------------------------------------------------------------
def salvar_dados():
    with open(ARQUIVO_DADOS, 'w', encoding='utf-8') as arquivo:
        json.dump(dados, arquivo, ensure_ascii=False, indent=2) # ensure_ascii=False mantém os acentos



# ------------------------------------------------------------
# EVENTOS DO BOT
# ------------------------------------------------------------
@bot.event # bot event é um evento que o bot vai escutar, por ex quando ele está pronto ou quando alguém manda mensagem!
async def on_ready():
    print(f'Bot {bot.user.name} está pronto para ajudar a for_code! :)')
    # o on_ready pode disparar mais de uma vez (se a conexão cair), então confere se a tarefa já não está rodando

    if not aviso_reuniao_14h.is_running():
        aviso_reuniao_14h.start()

    if not aviso_reuniao_14h55.is_running():
        aviso_reuniao_14h55.start()

    if not checar_eventos.is_running():
        checar_eventos.start()

@bot.event
async def on_voice_state_update(membro, antes, depois):
    if membro.bot:
        return
    if not reuniao_ativa:
        return

    categoria = discord.utils.get(
        membro.guild.categories,
        name=CATEGORIA_AVISO_REUNIAO
    )

    if not categoria:
        return

    canal_reuniao = discord.utils.get(
        categoria.voice_channels,
        name="🗣️ | 𝖱𝖾𝗎𝗇𝗂𝗈̃𝖾𝗌"
    )

    if not canal_reuniao:
        return

    agora = datetime.now(FUSO)
    membro_id = membro.id

    # Entrou na sala de reuniões
    if depois.channel == canal_reuniao and antes.channel != canal_reuniao:
        if membro_id not in presencas_reuniao:
            presencas_reuniao[membro_id] = {
                'tempo_total': 0,
                'entrada': None,
                'historico': []
            }

        presencas_reuniao[membro_id]['entrada'] = agora

        presencas_reuniao[membro_id]['historico'].append({
            'entrada': agora.strftime('%H:%M:%S'),
            'saida': None
        })

    # Saiu da sala de reuniões
    if antes.channel == canal_reuniao and depois.channel != canal_reuniao:
        if membro_id in presencas_reuniao:
            entrada = presencas_reuniao[membro_id]['entrada']

            if entrada is not None:
                tempo = (agora - entrada).total_seconds()
                presencas_reuniao[membro_id]['tempo_total'] += tempo
                presencas_reuniao[membro_id]['historico'][-1]['saida'] = agora.strftime('%H:%M:%S')
                presencas_reuniao[membro_id]['entrada'] = None


@bot.event
async def on_member_join(membro): # dispara quando alguém entra no servidor
    # dá o cargo inicial (o cargo do bot precisa estar ACIMA do "Calouro" na lista de cargos do servidor)
    cargo = discord.utils.get(membro.guild.roles, name=NOME_CARGO_INICIAL)
    if cargo:
        try:
            await membro.add_roles(cargo)
        except discord.Forbidden:
            print(f"Sem permissão pra dar o cargo {NOME_CARGO_INICIAL}!")

    # manda a mensagem de boas-vindas no canal certo
    canal = discord.utils.get(membro.guild.text_channels, name=NOME_CANAL_BOAS_VINDAS)
    if canal:
        embed = discord.Embed(
            title=f"Bem-vindo(a) à for_code, {membro.display_name}! 🎉",
            description=(
                "Aqui a gente aprende, programa e se diverte junto.\n\n"
                "👉 Dê uma olhada nos canais do servidor\n"
                "👉 Veja os próximos eventos com `!agenda`"
            ),
            color=discord.Color.green()
        )
        embed.set_thumbnail(url=membro.display_avatar.url) # foto de perfil do novato
        await canal.send(content=membro.mention, embed=embed)


@bot.event
async def on_message(message):
    if message.author.bot or not message.guild: # ignora outros bots e mensagens privadas
        return

    # IMPORTANTE: quando a gente sobrescreve o on_message, os comandos (!tocar etc) param de funcionar
    # a não ser que a gente chame isso aqui no final
    await bot.process_commands(message)


@bot.check # check global: roda antes de TODO comando
async def so_em_servidor(ctx):
    return ctx.guild is not None # comandos só funcionam dentro do servidor, não no privado


@bot.event
async def on_command_error(ctx, erro):
    if isinstance(erro, commands.MissingRequiredArgument): # faltou escrever alguma parte do comando
        await ctx.send(f"Faltou alguma coisa! Use assim: `!{ctx.command.name} {ctx.command.signature}`")
    elif isinstance(erro, commands.MissingPermissions): # tem que vir antes do CheckFailure, porque é um tipo dele
        await ctx.send("Você não tem permissão pra usar esse comando 😅")
    elif isinstance(erro, commands.CheckFailure):
        await ctx.send("Esse comando só funciona dentro do servidor!")
    elif isinstance(erro, commands.CommandNotFound):
        pass # comando que não existe, só ignora
    else:
        print(f"Erro no comando: {erro}")
        await ctx.send("Ops, algo deu errado por aqui 😵")



@bot.command()
async def responder(ctx, *, resposta: str):
    try:
        await ctx.message.delete() # apaga a mensagem da pessoa pra ninguém copiar a resposta
    except discord.Forbidden:
        pass # sem permissão de apagar mensagens, segue o jogo


# 
# 3) AGENDA DE EVENTOS DA for_code
# 

@bot.command()
@commands.has_permissions(manage_guild=True) # só quem tem a permissão "Gerenciar Servidor" (diretoria) cria evento
async def evento(ctx, data: str, hora: str, *, titulo: str):
    # uso: !evento 25/10/2026 19:00 Minicurso de Python
    try:
        # strptime transforma o texto em data; .replace(tzinfo=...) diz que é horário de Brasília
        quando = datetime.strptime(f"{data} {hora}", "%d/%m/%Y %H:%M").replace(tzinfo=FUSO)
    except ValueError:
        return await ctx.send("Formato inválido! Use: `!evento 25/10/2026 19:00 Minicurso de Python`")

    if quando <= datetime.now(FUSO):
        return await ctx.send("Essa data já passou 😅")

    dados['eventos'].append({
        'titulo': titulo,
        'quando': quando.isoformat(), # json não guarda datas, então salvo como texto e converto de volta quando precisar
        'canal_id': ctx.channel.id, # o aviso vai ser mandado no mesmo canal onde o evento foi criado
        'guild_id': ctx.guild.id,
        'avisado': False,
    })
    dados['eventos'].sort(key=lambda e: datetime.fromisoformat(e['quando'])) # deixa em ordem do mais próximo pro mais distante
    salvar_dados()
    await ctx.send(f"📅 Evento **{titulo}** marcado para {data} às {hora}! Vou avisar 30 minutos antes.")


@bot.command()
async def agenda(ctx):
    do_servidor = [e for e in dados['eventos'] if e['guild_id'] == ctx.guild.id] # só os eventos deste servidor
    if not do_servidor:
        return await ctx.send("Nenhum evento marcado por enquanto 📭")

    linhas = []
    for i, e in enumerate(do_servidor, start=1):
        quando = datetime.fromisoformat(e['quando'])
        linhas.append(f"**{i}.** {e['titulo']} - {quando.strftime('%d/%m/%Y às %H:%M')}")

    embed = discord.Embed(title="📅 Próximos eventos da for_code", description="\n".join(linhas), color=discord.Color.purple())
    await ctx.send(embed=embed)


@bot.command()
@commands.has_permissions(manage_guild=True)
async def cancelarevento(ctx, numero: int): # o número é o da lista do !agenda
    do_servidor = [e for e in dados['eventos'] if e['guild_id'] == ctx.guild.id]
    if numero < 1 or numero > len(do_servidor):
        return await ctx.send("Número inválido! Veja a lista com !agenda")

    removido = do_servidor[numero - 1] # -1 porque a lista começa no 0 mas a gente mostra a partir do 1
    dados['eventos'].remove(removido) # tira esse mesmo dicionário da lista geral
    salvar_dados()
    await ctx.send(f"🗑️ Evento **{removido['titulo']}** cancelado!")

@bot.command()
@commands.has_permissions(manage_guild=True)
async def finalizarreuniao(ctx):
    global reuniao_ativa
    categoria = discord.utils.get(
        ctx.guild.categories,
        name=CATEGORIA_AVISO_REUNIAO
    )

    if not categoria:
        return await ctx.send("Não encontrei a categoria da reunião!")

    canal_reuniao = discord.utils.get(
        categoria.voice_channels,
        name="🗣️ | 𝖱𝖾𝗎𝗇𝗂𝗈̃𝖾𝗌"
    )

    canal_relatorio = discord.utils.get(
        ctx.guild.text_channels,
        name=CANAL_RELATORIO_REUNIAO
    )

    if not canal_reuniao or not canal_relatorio:
        return await ctx.send("Não encontrei a sala ou o canal de relatórios!")

    agora = datetime.now(FUSO)
    tempo_minimo = TEMPO_MINIMO_PRESENCA * 60
    participantes = []

    for membro_id, registro in presencas_reuniao.items():
        tempo_total = registro['tempo_total']
        historico = registro['historico'].copy()

        # Calcula o tempo de quem ainda está na sala
        if registro['entrada'] is not None:
            tempo_total += (agora - registro['entrada']).total_seconds()

            if historico:
                historico[-1]['saida'] = agora.strftime('%H:%M:%S') + ' (em andamento)'

        if tempo_total >= tempo_minimo:
            membro = ctx.guild.get_member(membro_id)
            nome = membro.display_name if membro else f"ID {membro_id}"

            horarios = "\n".join(
                f"Entrada: {periodo['entrada']} | Saída: {periodo['saida'] or 'Não registrada'}"
                for periodo in historico
            )

            minutos = int(tempo_total // 60)
            segundos = int(tempo_total % 60)

            participantes.append(
                f"**{nome}** — {minutos} min {segundos} s\n{horarios}"
            )

    if participantes:
        relatorio = discord.Embed(
            title="📄 Lista de presença — Reunião",
            description="\n\n".join(participantes),
            color=discord.Color.green()
        )
        relatorio.set_footer(text=f"Relatório gerado em {agora.strftime('%d/%m/%Y às %H:%M')}")
        await canal_relatorio.send(embed=relatorio)
    else:
        await canal_relatorio.send(
            "📄 **Relatório de presença:** ninguém atingiu os 10 minutos mínimos."
        )

    # Reinicia os registros para uma próxima reunião
    presencas_reuniao.clear()
    reuniao_ativa = False

    await ctx.send(f"Relatório enviado em {canal_relatorio.mention}!")

@tasks.loop( #Loop para aviso inicial da reunião
    time=time(hour=14, minute=0, tzinfo=FUSO), # roda todo dia às 14:00
    reconect=True
)

async def aviso_reuniao_14h():
    if datetime.now(FUSO).weekday() != 5: # só roda no sábado
        return
    
    for guild in bot.guilds:
        cargo = discord.utils.get(
            guild.roles,
            name=CARGO_AVISO_REUNIAO
        )

        categoria = discord.utils.get(
            guild.categories,
            name=CATEGORIA_AVISO_REUNIAO
        )

        if not cargo or not categoria:
            continue

        canal = discord.utils.get(
            categoria.text_channels,
            name=CANAL_AVISO_REUNIAO
        )

        if canal:
            await canal.send(
                f"{cargo.mention}\n"
                "Hoje teremos reunião em alguns instantes!"
            )


@tasks.loop( #Loop que envia um aviso de reunião às 14:55, apenas aos sábados
    time=time(hour=14, minute=55, tzinfo=FUSO),
    reconnect=True
)
async def aviso_reuniao_14h55():
    if datetime.now(FUSO).weekday() != 5:
        return

    for guild in bot.guilds:
        cargo = discord.utils.get(
            guild.roles,
            name=CARGO_AVISO_REUNIAO
        )

        categoria = discord.utils.get(
            guild.categories,
            name=CATEGORIA_AVISO_REUNIAO
        )

        if not cargo or not categoria:
            continue

        canal = discord.utils.get(
            categoria.text_channels,
            name=CANAL_AVISO_REUNIAO
        )

        if canal:
            await canal.send(
                f"{cargo.mention}\n"
                "A reunião está para começar!"
            )



@tasks.loop(minutes=1) # confere a agenda de minuto em minuto
async def checar_eventos():
    agora = datetime.now(FUSO)
    mudou = False

    for e in dados['eventos']:
        falta = datetime.fromisoformat(e['quando']) - agora # subtrair duas datas dá um timedelta
        if not e['avisado'] and timedelta(0) < falta <= timedelta(minutes=30):
            canal = bot.get_channel(e['canal_id'])
            if canal:
                minutos = round(falta.total_seconds() / 60)
                await canal.send(f"⏰ Atenção! **{e['titulo']}** começa em {minutos} minutos!")
            e['avisado'] = True
            mudou = True

    # joga fora os eventos que já começaram
    restantes = [e for e in dados['eventos'] if datetime.fromisoformat(e['quando']) > agora]
    if mudou or len(restantes) != len(dados['eventos']): # só salva no arquivo se algo mudou
        dados['eventos'] = restantes
        salvar_dados()


@bot.command()
@commands.has_permissions(manage_guild=True)
async def iniciarreuniao(ctx):
    global reuniao_ativa

    if reuniao_ativa:
        return await ctx.send("Já existe uma reunião em andamento!")

    categoria = discord.utils.get(
        ctx.guild.categories,
        name=CATEGORIA_AVISO_REUNIAO
    )

    if not categoria:
        return await ctx.send("Não encontrei a categoria da reunião!")

    canal_reuniao = discord.utils.get(
        categoria.voice_channels,
        name="🗣️ | 𝖱𝖾𝗎𝗇𝗂𝗈̃𝖾𝗌"
    )

    if not canal_reuniao:
        return await ctx.send("Não encontrei a sala de reuniões!")

    agora = datetime.now(FUSO)

    presencas_reuniao.clear()

    for membro in canal_reuniao.members:
        if not membro.bot:
            presencas_reuniao[membro.id] = {
                'tempo_total': 0,
                'entrada': agora,
                'historico': [{
                    'entrada': agora.strftime('%H:%M:%S'),
                    'saida': None
                }]
            }

    reuniao_ativa = True

    await ctx.send(
        "🔔 **Reunião iniciada!** A contagem de presença começou."
    )


bot.run(os.getenv('TOKEN_DO_BOT'))

