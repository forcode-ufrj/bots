import discord
from discord import app_commands #Para criar comandos de barra
from discord.ext import voice_recv #Para gravar o áudio do usuário
from dotenv import load_dotenv #Para carregar o token do bot de forma segura
import wave  #Para manipular arquivos de áudio
import os
import logging #Para manipular logs no terminal e reduzir emissões desnecessárias
import threading #Para criar uma thread (mecanismo de sincronização) para gravar o áudio do usuário
import time #Para manipular o tempo de gravação do áudio do usuário
import numpy as np #Para somar e normalizar os áudios dos usuários em bloco (muito mais rápido que somar amostra por amostra)
from bisect import bisect_left #Para achar rapidamente os trechos que pertencem a cada bloco de áudio
from datetime import datetime #Para dar um nome único para a pasta de cada gravação

load_dotenv() #Carrega o arquivo .env para pegar o token do bot
TOKEN = os.getenv("Meu_token")
if not TOKEN: #Avisa de forma clara caso o .env não exista ou esteja sem o token
    raise SystemExit("Token não encontrado: confira se o arquivo .env existe e tem a variável Meu_token.")

PASTA_GRAVACOES = "gravacoes" #Pasta onde ficam as gravações, com uma subpasta para cada reunião

class GravadorPersonalizado(voice_recv.AudioSink): #Para receber separadamente o áudio de cada usuário, e evitar voz robótico quando as vozes se sobrepõem
    def __init__(self):
        super().__init__()
        self.audios = {}
        self.referencias = {} #Guarda, para cada usuário, o instante e o timestamp RTP do primeiro pacote recebido
        self.arquivos = {} #Arquivo .pcm aberto de cada usuário, o áudio vai direto para o disco para não lotar a memória nem se perder se o bot cair
        self.tamanhos = {} #Quantidade de bytes já gravada no arquivo de cada usuário
        self.pasta = os.path.join(PASTA_GRAVACOES, datetime.now().strftime("%Y-%m-%d_%H-%M-%S")) #Cada gravação tem a sua pasta, assim uma não sobrescreve a outra
        os.makedirs(self.pasta, exist_ok=True)
        self.finalizado = False #A biblioteca chama o cleanup() de novo quando o objeto é descartado, então é preciso evitar montar o áudio duas vezes
        self.lock = threading.Lock()

    def wants_opus(self):
        return False

    def write(self, user, data): #O write é chamado quando receber o áudio de algum usuário
        if user is None:
            usuario_id = data.packet.ssrc #Se o Discord ainda não identificou o usuário, usa o ssrc para não perder o começo da fala
        else:
            usuario_id = user.id

        pcm = data.pcm[:len(data.pcm) // 4 * 4] #Garante quadros completos (2 canais × 2 bytes), senão os canais esquerdo e direito se invertem
        if not pcm:
            return

        with self.lock:
            if usuario_id not in self.audios:
                self.audios[usuario_id] = [] #Gera uma lista para cada usuário assim que falar, armazenando separadamente
                self.referencias[usuario_id] = (time.monotonic(), data.packet.timestamp)
                self.arquivos[usuario_id] = open(os.path.join(self.pasta, f"usuario_{usuario_id}.pcm"), "wb")
                self.tamanhos[usuario_id] = 0

            instante_inicial, rtp_inicial = self.referencias[usuario_id]

            #O timestamp RTP do pacote é contínuo (48000 por segundo) e não sofre com o atraso da rede, por isso é ele que posiciona o trecho
            #Antes era usado o time.monotonic() de cada pacote, e o atraso variável da rede sobrepunha ou separava os trechos do mesmo usuário (voz robótica)
            decorrido_rtp = ((data.packet.timestamp - rtp_inicial) & 0xFFFFFFFF) / 48000

            self.arquivos[usuario_id].write(pcm)

            self.audios[usuario_id].append({
                "posicao": self.tamanhos[usuario_id], #Onde o trecho começa dentro do arquivo do usuário
                "tamanho": len(pcm),
                "timestamp": instante_inicial + decorrido_rtp #timestamp para guardar o tempo em que cada usuário fala, assim evitando que as vozes se sobreponham e gerando um áudio mais limpo
            })

            self.tamanhos[usuario_id] += len(pcm)

    #Responsável por realizar montar os áudios em um único arquivo, além de salvar o resultado no arquivo .wav (gravação)
    def cleanup(self):
        if self.finalizado:
            return
        self.finalizado = True

        with self.lock:
            for arquivo in self.arquivos.values():
                arquivo.close() #Fecha os arquivos .pcm para poder ler tudo que foi gravado

            todos_os_trechos = [
                dict(trecho, usuario=usuario_id)
                for usuario_id, trechos in self.audios.items()
                for trecho in trechos
            ]

        if not todos_os_trechos:
            print("Nenhum trecho de áudio foi recebido.")
            return

        taxa_amostragem = 48000
        bytes_por_quadro = 4  # 2 canais × 2 bytes por amostra

        primeiro_instante = min(
            trecho["timestamp"] for trecho in todos_os_trechos
        )

        todos_os_trechos.sort(
            key=lambda trecho: trecho["timestamp"]
        )

        # Calcula quantos quadros serão necessários no arquivo final.
        total_quadros = 0

        for trecho in todos_os_trechos:
            trecho["inicio"] = int(
                (trecho["timestamp"] - primeiro_instante)
                * taxa_amostragem
            )

            quantidade_quadros = (
                trecho["tamanho"] // bytes_por_quadro
            )

            total_quadros = max(
                total_quadros,
                trecho["inicio"] + quantidade_quadros
            )

        if total_quadros == 0:
            print("Os trechos recebidos não contêm áudio.")
            return

        inicios = [trecho["inicio"] for trecho in todos_os_trechos] #Já está em ordem, pois os trechos foram ordenados pelo timestamp
        maior_trecho = max(trecho["tamanho"] for trecho in todos_os_trechos) // bytes_por_quadro

        leitores = {
            usuario_id: open(os.path.join(self.pasta, f"usuario_{usuario_id}.pcm"), "rb")
            for usuario_id in self.audios
        }

        # O áudio é montado em blocos de 1 minuto para não ocupar muita memória em reuniões longas.
        quadros_por_bloco = taxa_amostragem * 60

        def mixar_bloco(inicio_bloco, fim_bloco): # Soma (em 32 bits) as vozes de todos os usuários que falam dentro do bloco
            bloco = np.zeros((fim_bloco - inicio_bloco) * 2, dtype=np.int32)

            for trecho in todos_os_trechos[bisect_left(inicios, inicio_bloco - maior_trecho):]:
                if trecho["inicio"] >= fim_bloco:
                    break

                leitor = leitores[trecho["usuario"]]
                leitor.seek(trecho["posicao"])
                amostras = np.frombuffer(leitor.read(trecho["tamanho"]), dtype=np.int16)

                posicao = (trecho["inicio"] - inicio_bloco) * 2
                de = max(0, -posicao) # Recorta o que começa antes ou termina depois do bloco
                ate = min(len(amostras), len(bloco) - posicao)

                if ate > de:
                    bloco[posicao + de:posicao + ate] += amostras[de:ate]

            return bloco

        # Primeira passada: descobre o maior pico da mixagem para reduzir o volume só se necessário (evita distorção por clipping)
        pico = 0

        for inicio_bloco in range(0, total_quadros, quadros_por_bloco):
            bloco = mixar_bloco(inicio_bloco, min(inicio_bloco + quadros_por_bloco, total_quadros))
            pico = max(pico, int(np.abs(bloco).max()))

        ganho = 32767 / pico if pico > 32767 else 1.0

        duracao_aproximada = (
            total_quadros / taxa_amostragem
        )

        #Sequência para confirmar que a compilação está contendo todos os usuários e áudios referentes
        print("Preparando o arquivo de áudio final...")

        caminho_audio = os.path.join(self.pasta, "gravacao.wav")

        # Segunda passada: mixa de novo, aplica o ganho e grava no arquivo .wav
        with wave.open(caminho_audio, "wb") as arquivo:
            arquivo.setnchannels(2)
            arquivo.setsampwidth(2)
            arquivo.setframerate(taxa_amostragem)

            for inicio_bloco in range(0, total_quadros, quadros_por_bloco):
                bloco = mixar_bloco(inicio_bloco, min(inicio_bloco + quadros_por_bloco, total_quadros))
                audio_pcm = np.clip(bloco * ganho, -32768, 32767).astype(np.int16)
                arquivo.writeframes(audio_pcm.tobytes())

        for leitor in leitores.values():
            leitor.close()

        print(f"Participantes gravados: {len(self.audios)}")
        print(f"Trechos recebidos: {len(todos_os_trechos)}")
        print(
            f"Duração aproximada: " #Garantir que comportou a duração de todos os áudios
            f"{duracao_aproximada:.2f} segundos"
        )
        print(f"Arquivo {caminho_audio} criado.")

logging.getLogger("discord.ext.voice_recv.reader").setLevel(logging.WARNING)
logging.basicConfig(level=logging.INFO) #Para reduzir a quantidade de logs desnecessários no terminal, deixando apenas os importantes

opus_path = os.path.join(os.path.dirname(discord.__file__), "bin", "libopus-0.x64.dll")
if os.path.exists(opus_path): #A DLL só existe no Windows, nos outros sistemas o discord.py carrega o Opus instalado no sistema
    discord.opus.load_opus(opus_path) #Para carregar o Opus, necessário para gravar o áudio do usuário


intents = discord.Intents.default()
bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot) #cria uma árvore de comandos para o bot
gravacao = None #Acrescenta uma variável para armazenar o áudio gravado
arquivo_audio = "gravacao.wav" #Nome do arquivo de áudio que será gravado
sink = None #Variável para armazenar o sink do áudio



@bot.event #evento para o bot reconhecer que está conectado
async def on_ready():
    await tree.sync() #O bot aguarda até que os comandos sejam sincronizados
    print(f"For Record conectado como: {bot.user}") #Mensagem de teste para saber se o bot se conectou corretamente
    print("O bot está pronto para gravar tudo!")

@tree.command(name="gravar", description="Inicia a gravação da reunião") #Cria o comando /gravar, que inicia a gravação da reunião
async def gravar(interaction: discord.Interaction):
    if not interaction.user.voice: #Teste para verificar se o usuário esta em um canal de voz
        await interaction.response.send_message( 
            "Se não estiver ninguém em canais de voz eu não trabalho!",
            ephemeral=True
        )
        return

    if interaction.guild.voice_client is not None: #Evita iniciar uma segunda gravação se o bot já estiver na chamada
        await interaction.response.send_message(
            "Já estou gravando por aqui! Use /parar para encerrar a gravação atual.",
            ephemeral=True
        )
        return

    canal = interaction.user.voice.channel

    try:
        vc = await canal.connect(cls=voice_recv.VoiceRecvClient) #Conecta o bot ao canal de voz do usuário que digitou o comando
        sink = GravadorPersonalizado()
        vc.listen(sink) #Inicia a gravação do áudio
        await interaction.response.send_message( #Confirma que se conectou enviando uma mensagem
            "Pode deixar com o record! Vou gravar tudo que for dito aqui",
            ephemeral=True
        )
    except Exception as e: #Caso haja erro na conexão
        await interaction.response.send_message(
            f"Não consegui conectar: {e}",
            ephemeral=True
        )


@tree.command(name="parar", description="Encerra a gravação") #Criação do comando /parar para interromper a gravação
async def parar(interaction: discord.Interaction):
    if interaction.guild.voice_client is None: #Condicional para reconhecer se está na chamada
        await interaction.response.send_message(
            "Não estou conectado a um canal de voz.",
            ephemeral=True
        )
        return

    await interaction.guild.voice_client.disconnect() #Com essa linha, se estiver desconecta

    await interaction.response.send_message( #Mensagem de resposta para a saída
        "Record parando a fita, já já estará pronta para ser ouvida!",
        ephemeral=True
    )




bot.run(TOKEN) #Lerá o token e iniciará o bot