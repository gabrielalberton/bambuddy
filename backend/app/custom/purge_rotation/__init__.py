"""custom(purge-rotation): rodízio do local da linha de purga na A1.

Em vez de a A1 desenhar a linha de purga sempre no mesmo lugar (X108-158, Y=-0,5), cada impressão enviada
pelo Bambuddy usa o próximo local livre de uma grade na frente da placa. O dono só limpa as linhas quando os
locais acabam e avisa pelo botão "Limpei as linhas". Ver ``custom/docs/rodizio-purga.md``.

- ``layout``: os locais e as áreas que cada um ocupa.
- ``gcode``: reescreve o início de fábrica para outro local e confere o percurso baixo contra os locais usados.
- ``store``: a "memória" (locais usados por impressora), em ``data/custom/purge_rotation.json``.
- ``hooks``: chamados pelo agendador (antes do envio) e pelo início de impressão.
- ``router``: API ``/custom/purge-rotation``.
"""
