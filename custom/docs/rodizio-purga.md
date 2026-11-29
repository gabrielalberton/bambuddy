# Rodízio da linha de purga (`custom(purge-rotation)`)

Pedido do Gabriel em 2026-11-29: a A1 desenha a linha de purga sempre no mesmo lugar (X108-158, Y=-0,5) e ela
precisa ser raspada depois de cada impressão. Com o rodízio, cada impressão enviada pelo Bambuddy desenha a linha
no próximo local livre de uma grade na frente da placa. As linhas só são limpas quando os locais acabam (ou quando
uma peça precisa do espaço), e o Bambuddy guarda a memória de quais locais já têm linha. O botão **Limpei as
linhas** zera essa memória.

Vale só para a **A1** (placa de 256 x 256 mm) e só para o **início de fábrica** do Bambu Studio (perfil 20260513).
Qualquer outro início segue sem alteração.

## Os locais

18 locais, usados nesta ordem (X = começo do ritual, que ocupa 50 mm para a direita):

| Locais | Y da linha | X | Onde |
|---|---|---|---|
| 1 | -0,5 | 108 | o de fábrica, na margem da frente (fora da área útil) |
| 2 | -0,5 | 35 | margem da frente, à esquerda |
| 3 a 6 | 5,5 | 22 / 76 / 130 / 184 | 1ª fileira dentro da área útil |
| 7 a 10 | 11,5 | idem | 2ª fileira |
| 11 a 14 | 25,5 | idem | 3ª fileira |
| 15 a 18 | 31,5 | idem | 4ª fileira |

- As fileiras ficam a 6 mm uma da outra: a 2ª linha (Y + 1,5, que só sai quando a impressora calibra o fluxo)
  cabe sem encostar na fileira seguinte.
- O vão entre a 2ª e a 3ª fileira é de propósito. A malha de nivelamento da A1 tem 7 x 7 pontos de toque de 36 em
  36 mm e a fileira da frente fica em **Y=20** (medido com `G29 A1 X4 Y4 I248 J248`). Nenhum local chega a menos de
  3 mm desses pontos, para o bico nunca tocar a mesa em cima de uma linha antiga.
- Com as 4 fileiras a faixa avança 35 mm para dentro da área útil. `inner_rows` (0 a 4, na tela "Fileiras dentro da
  área útil") limita isso; com 0 só os 2 locais da margem são usados.
- Cada local reserva um retângulo `[X-1, X+51] x [Y-2, Y+3,5]`, que cobre as duas linhas com a largura da parte
  grossa (`layout.py`).

## O que muda no G-code

O início de fábrica risca a placa em quatro trechos, todos no mesmo lugar: os 21 toques de limpeza do bico a
170 °C, o posicionamento antes do `G2814`, a linha de purga e a 2ª linha. `gcode.rotate` desloca só as palavras
X/Y dessas **35 linhas**. Extrusão, velocidades, alturas e temperaturas ficam iguais. Entram duas linhas:

- `G1 Z5 F1200` antes de ir ao local da linha (depois do homing a altura não é conhecida);
- `G1 Z2 F1200` no lugar do `G1 Z0.2` que fecha o início. O 1º deslocamento do fatiador sai da linha sem salto e,
  a 0,2 mm, arrastaria as linhas antigas no caminho. O fatiador desce de novo antes da 1ª extrusão da peça
  (conferido por simulação em cada arquivo, nos dois caminhos dos blocos condicionais `M622`).

As linhas inseridas são marcadas com `; [rodizio]`. O arquivo guardado no Bambuddy não muda: a impressora recebe
uma cópia temporária do 3MF com o G-code da placa e o `.gcode.md5` refeitos.

Com a placa limpa e o local 1 livre, o arquivo vai **intacto** (é o comportamento de fábrica).

## Quando a impressão é barrada

O item da fila falha com a explicação, e o celular recebe um Web Push urgente. Nada é enviado para a impressora.

| Situação | Mensagem |
|---|---|
| Todos os locais usados | "os N locais estão usados" |
| A peça (qualquer trecho abaixo de 1,5 mm de altura) passa a menos de 5 mm de um local usado | "a peça passa a X mm de linhas antigas (local …)" |
| A área que o início manda nivelar (`G29 … X Y I J`, a caixa da 1ª camada) chega a menos de 2 mm de um local usado | "a área de nivelamento desta peça pega linhas antigas" |
| Nenhum local livre passa na conferência do percurso | "nenhum local livre passou na conferência do percurso" |
| Início que não é o de fábrica **e** o caminho dele encosta em local usado | "o início deste arquivo não é o de fábrica conferido" |
| Arquivo ilegível com linhas na placa, ou memória ilegível/impossível de gravar | "não consegui conferir/ler/gravar…" |

Em todos os casos a saída é a mesma: limpar as linhas e tocar em **Limpei as linhas**.

Regras de escolha do local (`planner.py`):

- os dois locais da margem são sempre candidatos (mesmo Y da linha de fábrica, que o fatiador já respeita);
- um local de dentro da área útil é pulado quando a peça passaria a menos de 5 mm dele (ela imprimiria por cima
  da linha nova);
- o início reescrito é simulado: fora do próprio local, nenhum movimento baixo (Z < 1,5 mm, toque ou altura
  desconhecida) pode passar a menos de 5 mm de um local usado; dentro do próprio local a folga é de 2 mm.

## A memória

`data/custom/purge_rotation.json`, por impressora: `enabled`, `inner_rows`, `used`, `pending`, `cleaned_at`.

- **Reserva:** o local passa a "usado" quando o Bambuddy manda o arquivo. Se o envio falhar, o local continua
  reservado (erro para o lado seguro); o mesmo item reenviado devolve a reserva antes de escolher de novo.
- **Confirmação:** quando a impressora anuncia o início (até 15 min depois), a reserva é confirmada. Um local
  "enviado, aguardando o início" aparece tracejado na tela e pode ser liberado à mão.
- **Impressão de fora** (Bambu Studio, Handy, painel): não passa pelo rodízio, então a linha foi no local 1. Ele é
  marcado como usado e, se já havia linhas na placa, sai um Web Push de aviso.
- **Ligar o rodízio** com a memória vazia marca o local 1 como usado (era onde a linha saía).
- **Limpei as linhas** apaga `used` e `pending` e grava `cleaned_at`.
- Arquivo corrompido não vira "placa limpa": as impressões são barradas até alguém olhar.
- Trabalhos do plotter de caneta (`penplot_`) são ignorados.

## A tela

No card da impressora (modo compacto), um chip com **usados/total** (azul; laranja com até 2 livres; vermelho sem
nenhum; cinza "desl." com o rodízio desligado). Tocar abre o painel:

- chave liga/desliga do rodízio nesta impressora;
- mapa da frente da placa com os 18 locais (usado, livre, próximo, aguardando o início);
- tocar num local mostra de quando é a linha e de onde veio, com o botão **Liberar** / **Marcar usado**;
- fileiras dentro da área útil (0 a 4);
- **Limpei as linhas**, em dois toques (o segundo confirma que a placa está sem nenhuma linha).

O chip é desenhado por `PrinterPrefsChips` (arquivo nosso), então não há gancho novo no frontend do upstream.

## API

| Rota | Permissão | O que faz |
|---|---|---|
| `GET /api/v1/custom/purge-rotation/{id}` | `printers:read` | locais, usados, próximo livre |
| `POST /api/v1/custom/purge-rotation/{id}/reset` | `printers:control` | "Limpei as linhas" |
| `PUT /api/v1/custom/purge-rotation/{id}` `{enabled?, inner_rows?}` | `printers:control` | liga/desliga, limita fileiras |
| `PUT /api/v1/custom/purge-rotation/{id}/slots/{n}` `{used}` | `printers:control` | marca ou libera um local |

## Interruptores

- `BAMBUDDY_CUSTOM_PURGE_ROTATION=0` no contêiner: desliga tudo (ganchos sem efeito, chip some).
- Por impressora: a chave do painel (`enabled`, desligado por padrão).
- `inner_rows`: quantas fileiras entram na área útil.

Rollback sem mexer em código: desligar a chave **depois de limpar as linhas**.

## Limites e riscos conhecidos

- **Imprimir de fora do Bambuddy com linhas dentro da área útil é o maior risco.** O início de fábrica sai do
  local 1 a 0,2 mm de altura e vai direto para a peça; se houver linha antiga no caminho, o bico a arrasta. O
  mesmo vale para desligar o rodízio com linhas na placa. O painel avisa, mas não impede.
- Reimprimir pelo painel da impressora um arquivo que o Bambuddy mandou repete a linha no local daquele envio
  (a memória marca o local 1).
- O aviso de início não chega se o Bambuddy reiniciar entre o envio e o começo da impressão: a reserva fica
  "aguardando", que é o lado seguro.
- A checagem de "mesa vazia" pela câmera não conhece as linhas. Não foi medido quantas ela tolera antes de
  acusar mesa ocupada; a verificação nova está em [`custom/TODO.md`](../TODO.md).
- Não medido: o que o `G2814` faz exatamente (o deslocamento só o leva junto com a linha); quanto uma linha
  antiga solta depois de vários ciclos de aquecimento da mesa.
- O ponto de toque do `G28` simples é o centro da placa (visto em vídeo em 2026-11-28), longe da faixa.
- Mudança no início de fábrica (novo perfil do Bambu Studio) faz o reconhecimento falhar: os arquivos seguem
  intactos e a linha volta ao local 1. O teste `test_reconhece_o_inicio_de_fabrica…` usa o início real
  (`backend/tests/custom/fixtures/a1_factory_start_20260513.gcode`); ao trocar de perfil, atualizar o fixture e
  as constantes de `gcode.py`.

## Validação (2026-11-29)

- Planejador rodado, só leitura, sobre as 84 placas fatiadas guardadas no Bambuddy (arquivo e biblioteca):
  o início de fábrica foi reconhecido em todas as 76 impressões normais (as outras 8 são planos do plotter e dois
  arquivos de teste com início modificado); com a placa limpa, as 84 seguem intactas no local 1.
- Com o local 1 usado, 66 vão para o local 2 e 13 são barradas: são peças que começam a menos de 8 mm da borda
  da frente (16 das 84 placas) e continuam pedindo a limpeza da linha, como hoje. Com 10 locais usados, 17
  barradas; com 17 usados, 27.
- Tempo do planejamento: mediana 1 s, máximo 9 s (G-code de 20 MB).
- Tela conferida a 390 x 844 no card real: a linha de controles fecha em 375 px (largura útil do card), sem
  rolagem horizontal; o painel ocupa a parte de baixo da tela sem rolagem interna.
- No servidor de produção (13:40, depois do deploy): o `_prepare` do gancho rodou sobre os dois arquivos que
  esperavam na fila, sem enviar nada à impressora. Adaptador de rosca (biblioteca 127) com o local 1 usado: local 2;
  raspador de cabeçote (biblioteca 122, placa 4) com os locais 1 e 2 usados: local 3. Em ambos: início
  reconhecido, 35 linhas alteradas, `.gcode.md5` e zip conferidos, cópia temporária apagada.
- Rodízio ligado na impressora às 13:42 (local 1 marcado pela linha antiga que estava na placa).
- Na impressora: a 1ª impressão com o início reescrito foi o adaptador de rosca (PETG, 222 camadas, 14:17 a
  15:17), no **local 2**. Com a mesa parada, a câmera externa mostra a linha na margem da frente à esquerda
  (X35-85), com a gota do começo e um rabicho curto na saída; a peça terminou inteira. Durante a impressão a
  câmera sai com muito ruído e não serve para conferir a linha.
- 2ª impressão com o início reescrito: raspador de cabeçote (PETG, 500 camadas, 15:31 a 17:46), no **local 3**
  (1ª fileira dentro da área útil). Terminou inteiro, sem pausa depois da 1ª camada. Houve uma pausa no homing
  (15:32) pela checagem de placa da câmera, com diferença de 14,1 % e a placa vazia: falso positivo, retomada à
  mão. Causa não investigada. Não foi possível ver a linha do local 3 na câmera externa (fica sob a peça e a
  imagem é ruidosa); a conferência fica para quando o Gabriel limpar a placa.
- Observado nessa impressão: entre 14:19:52 e 14:21:04, no bloco de carga do filamento (`M620`...`M621`, troca
  de PLA branco por PETG cinza, mesa recuada) e antes dos toques, apareceu um fio branco fino na margem da frente
  (X~108-169 e X~2-25). Hipótese: baba do bico no deslocamento da troca de filamento. No início de fábrica os
  toques e a linha passam nesse mesmo trecho; com a linha em outro local o fio fica exposto. Ficou fora do
  caminho da peça. Não medido: se acontece em toda troca de filamento ou só com material que escorre mais.

## Código

- `backend/app/custom/purge_rotation/`: `layout.py` (grade), `gcode.py` (reescrita e simulação do percurso),
  `planner.py` (escolha do local e bloqueios), `store.py` (memória), `hooks.py` (agendador e início de impressão),
  `router.py` (API).
- `frontend/src/custom/printer/PurgeRotationChip.tsx`; textos em `frontend/src/custom/i18n/` (`custom.purge.*`).
- Testes: `backend/tests/custom/test_purge_rotation.py`, `test_purge_rotation_dispatch.py`,
  `frontend/src/custom/__tests__/purgeRotationChip.test.tsx`.
- Ganchos no upstream: ver `custom/CUSTOMIZATIONS.md`.
