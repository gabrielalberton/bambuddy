# A fazer no fork

Ideias aprovadas pelo Gabriel que ainda não viraram código. Ao começar uma, mova o conteúdo para o documento da
personalização em `custom/docs/` e apague daqui.

## Verificação própria de prato vazio (pedido em 2026-11-29)

**O quê:** trocar a checagem de "mesa vazia" de hoje por uma nossa, mais robusta contra restos de impressão e
anomalias. Hoje (`plate_detection.py` do upstream + `native_plate_detection.py`) a foto da câmera é comparada com
uma referência da mesa vazia: tons de cinza, desfoque 51 x 51, diferença média dentro da área e um limiar único
(1,0 % de 255). Uma peça pequena, um fio ou uma linha de purga somem na média; mudança de luz dispara alarme falso.

**Por que agora:** já sabemos, antes de olhar a foto, onde a impressão anterior encostou na mesa:

- a caixa da 1ª camada e a caixa total da peça (G-code: `G29 A1 X Y I J`, cabeçalho do fatiador, percurso baixo
  que o rodízio já simula em `purge_rotation/gcode.py::scan`);
- onde há linha de purga e onde não há (`data/custom/purge_rotation.json`).

Com isso a pergunta deixa de ser "a foto inteira parece com a referência?" e vira três perguntas locais:

1. **Dentro da caixa da última peça** (com margem): sobrou alguma coisa? É onde resto de peça, brim, saia e
   suporte ficam.
2. **Na faixa das linhas de purga:** o que a câmera vê bate com a memória do rodízio? Linha onde a memória diz
   "livre" é sobra; local "usado" sem linha é memória errada (ou o Gabriel limpou e não avisou).
3. **No resto da mesa:** há algo que não devia estar ali (ferramenta, peça caída, fio)?

**Como (rascunho, a decidir quando for implementar):**

- projetar as coordenadas da mesa (mm) na imagem a partir dos 4 cantos que a área em quadrilátero já guarda
  (`plate_roi_quad.py`); a conta da projeção (homografia) ainda não existe no backend e entra aqui;
- comparar por região, com normalização local de luz e bordas/textura (por exemplo SSIM ou diferença de
  gradiente) em vez da média de cinza da área inteira; a textura do PEI dá muito ruído na diferença bruta;
- usar as duas câmeras (nativa com luz própria, externa de cima) e exigir concordância;
- aproveitar o conjunto de fotos rotuladas que já é gravado a cada "prato limpo"
  (`data/custom/plate-clear-dataset`, `BAMBUDDY_CUSTOM_PLATE_CLEAR_DATASET`) para medir falso positivo e falso
  negativo antes de trocar o detector, e depois para treinar um classificador pequeno, se a regra fixa não bastar;
- resposta com motivo e recorte da imagem: "vazia", "resto na área da peça", "linha fora do lugar", "objeto
  estranho", e não só um número.

**Onde encaixa:** liberação da fila (`require_plate_clear`), botão "Limpei as linhas" (a câmera confirma que as
linhas saíram antes de zerar a memória) e, no futuro, a retirada automática da peça (conferir que ela saiu).

**Antes de começar, medir:** quantas linhas de purga a checagem atual tolera sem acusar "mesa ocupada" (não foi
medido); taxa de erro da checagem atual no conjunto rotulado.
