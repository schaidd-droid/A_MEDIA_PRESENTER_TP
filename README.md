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
  progresso. Tamanho da fonte ajustável.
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
   **Aplicar letra**.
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

Dependências: `PySide6`, `numpy` e `imageio-ffmpeg` (este último só para
exportar MP4; se não estiver presente, o programa procura um `ffmpeg`
instalado no sistema).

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
python -m PyInstaller --noconfirm --onefile --windowed --name "A_Media_Presenter_TP" --icon logo.ico --add-data "a_media_presenter_tp_logo.png;." A_Media_Presenter_TP.py
```

O executável sai em `dist\A_Media_Presenter_TP.exe`, já com o ícone e o logo.

## Versão

- **v1.0.0** — primeira versão: áudio + letra (TXT/PDF/colado), Modo Timing
  manual, sincronização automática por batidas, prévia do TP, telão em tela
  cheia, exportação MP4 e projeto em JSON.
