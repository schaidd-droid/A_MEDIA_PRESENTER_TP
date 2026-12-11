# A Media Presenter TP — Teleprompter

Programa irmão do **A Media Presenter — Cronômetro & Relógio**. Ele carrega o
áudio de uma música e a letra, sincroniza a rolagem da letra com a música e
serve de teleprompter (TP) para os músicos da banda: prévia na tela, saída ao
vivo para o **telão** em tela cheia e exportação de **vídeo MP4** com a letra
rolando sincronizada.

## O que ele faz

- **Áudio**: MP3, WAV, OGG, FLAC e M4A, com tocar/pausar/parar, barra de
  busca, tempo atual/total e volume.
- **Letra**: arquivo `.txt`, arquivo `.pdf` (texto) ou colar o texto na caixa
  e clicar em **Aplicar letra** (uma linha por verso).
- **Transcrição automática (IA)**: só com o áudio carregado, o botão
  **🎤 Transcrever letra (IA)** ouve a música e escreve a letra já
  sincronizada, frase por frase estilo videokê, com o tempo de cada palavra.
  O botão **🎬 Transcrever e gerar MP4** faz a transcrição e já exporta o
  vídeo, sem parar para revisar.
- **Modo Timing (manual)**: toque a música e aperte **Espaço** no começo de
  cada linha; **Backspace** volta uma linha.
- **Sincronizar por batidas (automático)**: o programa analisa o áudio,
  detecta as batidas e o andamento (BPM) e distribui as linhas nas batidas.
  Resoluções: *Proporcional* (pelo tamanho da linha), *1 batida*,
  *2 batidas* ou *Compasso (4 batidas)*. Use o botão
  **Início da letra = posição atual** para marcar onde o canto começa.
- **Tabela de linhas**: clique numa linha para ir ao tempo dela; tempo
  (`mm:ss.mmm`) e texto são editáveis; ajuste fino com **−0,1s / +0,1s**;
  inserir e apagar linhas.
- **Prévia do TP**: linha atual grande e colorida (branco, verde, amarelo ou
  laranja), anteriores e próximas menores, rolagem suave e barra de
  progresso. Tamanho da fonte ajustável. Com **Destacar palavras (videokê)**
  ligado, as palavras da linha atual acendem conforme são cantadas — na
  prévia, no telão e no MP4.
- **Telão**: escolha a tela (monitor/projetor) e clique em **▶ ABRIR TELÃO**
  para a saída em tela cheia; **■ FECHAR TELÃO** ou **Esc** no telão fecha.
- **Exportar MP4**: vídeo 1920×1080 ou 1280×720, 30 fps, com o áudio
  original da música.
- **Projeto**: salve e reabra o trabalho (áudio, linhas com tempos, fonte,
  cor e início da letra) num arquivo `.json`.

## Como usar (passo a passo)

1. **Abrir áudio** — escolha o arquivo da música. O programa analisa as
   batidas automaticamente (aparece o BPM detectado).
2. **Letra** — abra o `.txt`/`.pdf` ou cole o texto e clique em
   **Aplicar letra**. *Ou pule esta etapa*: clique em
   **🎤 Transcrever letra (IA)** e o programa escreve a letra a partir do
   áudio, já com os tempos de cada frase e palavra (veja a seção
   *Transcrição automática* abaixo). Nesse caso, confira e corrija a letra
   na tabela e vá direto ao passo 5.
3. **Sincronize** de um dos dois jeitos:
   - *Automático*: posicione no começo do canto, clique em
     **Início da letra = posição atual**, escolha a resolução e clique em
     **🥁 Sincronizar por batidas**.
   - *Manual*: ligue o **Modo Timing**, toque a música e aperte **Espaço**
     no começo de cada linha.
4. **Confira e ajuste** na tabela de linhas (clique para ouvir o trecho,
   −0,1s/+0,1s para o ajuste fino).
5. **Telão**: escolha a tela e clique em **▶ ABRIR TELÃO**.
6. **Vídeo**: **Exportar MP4…** gera o arquivo para usar onde quiser.
7. **Salvar projeto…** guarda tudo para continuar depois.

## Transcrição automática (IA)

Com o áudio carregado, **🎤 Transcrever letra (IA)** reconhece o canto e
preenche a tabela com as frases e os tempos (inclusive palavra por palavra,
para o destaque estilo videokê). Depois é só pausar, clicar numa linha para
ouvir o trecho e corrigir texto ou tempo na tabela — editar o texto de uma
linha apaga os tempos das palavras dela (o destaque volta a ser da linha
inteira).

- **Modelo**: *Rápido (base)*, *Equilibrado (small)* ou
  *Melhor p/ canto (medium)*. Quanto maior, melhor o reconhecimento do
  canto — e mais demorada a transcrição.
- **Idioma**: *Automático* ou o idioma da música (português, inglês,
  espanhol, francês, alemão, italiano). Se souber o idioma, escolha: ajuda.
- **Primeira vez**: o modelo escolhido é baixado para a pasta de dados do
  programa (precisa de internet só nesse momento) — aproximadamente
  **150 MB** (base), **500 MB** (small) ou **1,5 GB** (medium). Depois disso
  a transcrição funciona **offline**, sem internet.
- **Seja honesto com o resultado**: canto com banda atrás é difícil até para
  a IA — espere alguns erros de palavra, principalmente em trechos com
  backing vocal, eco ou mixagem densa. A revisão na tabela continua
  importante antes do show ou do vídeo final.
- **🎬 Transcrever e gerar MP4**: transcreve e já exporta o vídeo
  (`<nome do áudio>_TP.mp4`, ao lado do arquivo de áudio) com as opções
  atuais de resolução/fonte/cor, sem parar para revisar.

## Atalhos de teclado

| Tecla | Ação |
|---|---|
| Espaço | Tocar/pausar (no Modo Timing: marcar linha) |
| Backspace | Modo Timing: voltar uma linha |
| ← / → | Voltar/avançar 5 segundos |
| ↑ / ↓ | Linha anterior/seguinte |
| R | Voltar ao início |
| F11 | Abrir/fechar o telão |
| Esc | Fechar o telão |

## Rodar pelo código-fonte

Requer Python 3.10+:

```
pip install -r requirements.txt
python A_Media_Presenter_TP.py
```

Dependências: `PySide6`, `numpy`, `imageio-ffmpeg` (só para exportar MP4;
se não estiver presente, o programa procura um `ffmpeg` instalado no
sistema) e `faster-whisper` (transcrição automática; o modelo de IA é
baixado na primeira utilização).

## Builds para Mac e Windows (GitHub Actions)

Suba estes arquivos para um repositório no GitHub — `A_Media_Presenter_TP.py`,
`a_media_presenter_tp_logo.png`, `logo.icns`, `logo.ico`, `requirements.txt`
e a pasta `.github` — e as duas builds rodam sozinhas a cada envio (ou
manualmente em **Actions > Build macOS app / Build Windows app > Run
workflow**). Baixe os artefatos na seção **Artifacts** da execução:

- **A_Media_Presenter_TP_mac** — `.zip` com o `.app` do Mac dentro. Na
  primeira vez, abra o aplicativo com **botão direito > Abrir** (ele não é
  assinado com certificado Apple).
- **A_Media_Presenter_TP_windows** — o `A_Media_Presenter_TP.exe` do Windows,
  já com ícone e logo.

## Compilar no Windows (alternativa manual)

Na pasta do programa, com o PyInstaller instalado (`pip install pyinstaller`):

```
python -m PyInstaller --noconfirm --onefile --windowed --name "A_Media_Presenter_TP" --icon logo.ico --add-data "a_media_presenter_tp_logo.png;." --collect-all faster_whisper --collect-all ctranslate2 A_Media_Presenter_TP.py
```

O executável sai em `dist\A_Media_Presenter_TP.exe`, já com o ícone e o logo.

## Versão

- **v1.1.0** — transcrição automática da letra a partir do áudio
  (faster-whisper, com tempos palavra por palavra), destaque de palavras
  estilo videokê na prévia, no telão e no MP4, botão
  **🎬 Transcrever e gerar MP4** e escolha de modelo/idioma da IA.
- **v1.0.0** — primeira versão: áudio + letra (TXT/PDF/colado), Modo Timing
  manual, sincronização automática por batidas, prévia do TP, telão em tela
  cheia, exportação MP4 e projeto em JSON.
