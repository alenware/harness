# Plan de generación en Higgsfield (propuesta, pendiente de aprobar)

Costes consultados el 28 nov 2026 con `estimate_*` (no se ha generado nada).
Saldo: **219,6 créditos** (plan starter).

## Cambio a LawBounties (29 nov 2026)

- Nuevo nombre y nueva historia, pegada al repo: leyes y prueba en Bend (#23),
  verificador y escrow con recibo Ed25519 (#24). Ver `guion.md`.
- Imágenes y clips: se reutilizan todos. Ningún plano lleva texto, así que el
  cambio de nombre no gasta créditos. El plano 10 pasa a imagen fija
  (`plano-10-clave.png`): su clip enseñaba una fianza volando hacia un retador.
- Locución nueva: hay que generarla otra vez (unos 6,15 créditos con
  `text2speech_v2`, voz Dylan). Saldo: **2,01**: no alcanza. Hace falta
  recargar o grabarla a mano. Después, rehacer los cortes `BLOCKS` de
  `mezclar_voz.py` para la toma nueva.
- La música de `musica-v1.mp3` (174 s) sirve tal cual.

## Estado (28 nov 2026, tarde)

- Estilo aprobado: fondo casi negro, líneas de neón muy finas (violeta
  `#9945FF` y menta `#4be3a4`), sin texto en la imagen. Los rótulos se ponen
  en la edición. Las pancartas de tela de la primera prueba quedan descartadas.
- Hechas las 14 imágenes clave en `higgsfield/plano-NN-clave.png` (la del
  plano 5 es `plano-05-clave-v2.png`) y un clip de prueba del plano 5.
- Gastado: 55 créditos. Saldo: **164,6**.
- Higgsfield admite 4 trabajos a la vez: generar en tandas de 4.
- Hechos 6 clips de 5 s (MAGI-2, 1080p, sin audio) en
  `higgsfield/plano-NN-clip.mp4`: planos 1, 2, 3, 4, 12 y 13. 75 créditos.
  Saldo: **89,6**. El plano 14 no lleva clip: imagen fija y fundido.
- Higgsfield admite solo 2 vídeos a la vez: lanzarlos de dos en dos.
- Hechos también los cuatro momentos de los planos 8, 9, 10 y 11
  (`plano-NN-clip.mp4`, 5 s cada uno, cámara fija para montar el terminal
  encima). 50 créditos. Saldo: **39,6**.
- Primer montaje con rótulos: `montaje-v1.mp4` (174 s, 1080p, sin audio), hecho
  con `montar.py` y ffmpeg, sin gastar créditos. Los rótulos están en
  `rotulos.ass`. Fuente provisional Bahnschrift: Space Grotesk no está
  instalada (`--font` la cambia).
- Presupuestado, sin generar: locución completa 6,15 créditos
  (`text2speech_v2`, voz Holden) y música instrumental de 174 s 25,29
  (`elevenlabs_music_v2_5`). Las dos suman 31,44 de 39,6; repetir un clip
  (12,5) ya no cabría.
- Locución generada: `higgsfield/locucion-v1.mp3` (una toma de 152,7 s, voz
  Holden). `mezclar_voz.py` la corta en 15 bloques por sus pausas y coloca
  cada uno en su momento del guion: salen `locucion-174s.m4a` y
  `montaje-v2.mp4` (vídeo con rótulos y voz). Los cortes se pusieron contando
  pausas, no escuchando: hay que oírlo entero una vez. 6,15 créditos.
  Saldo: **33,45**.
- Terminales T1–T6 animados sobre las pantallas de los planos 6–11
  (`terminales.py`, dibujados con Pillow y montados por `montar.py`, sin gastar
  créditos): texto que se escribe, PASS en menta, FAIL y FALSE en rojo,
  contraejemplo marcado, contador «2 SOL», etiquetas de gates y candados, y
  cámara que entra y sale de cada pantalla. Las líneas de gates de T5a y T6
  salen de las rondas guardadas con `print_gates.render`. Los demás clips
  llevan un acercamiento lento y los rótulos entran con un rebote.
- Locución repetida con otra voz: `higgsfield/locucion-v2.mp3` (voz Dylan,
  117,9 s; la de Holden duraba 152,7 s y sonaba plana). Mismo texto, con cada
  bloque en su párrafo y algo más de énfasis en la puntuación. `mezclar_voz.py`
  usa ya esta toma; `montaje-v2.mp4` lleva la voz nueva. Como la toma es más
  corta, quedan más silencios entre bloques. Los cortes siguen sin oírse:
  hay que escucharlo entero una vez. 6,15 créditos. Saldo: **27,30**.
- Música generada: `higgsfield/musica-v1.mp3` (instrumental electrónica de
  174 s, `elevenlabs_music_v2_5`). `mezclar_musica.py` la pone bajo la voz
  (baja sola cuando se habla, más baja aún en la disputa, 1:42–2:16) y
  escribe `montaje-v3.mp4`: vídeo, rótulos, voz y música. Niveles medidos,
  no escuchados: hay que oírlo. 25,29 créditos. Saldo: **2,01**; ya no cabe
  repetir nada.

Lo que sigue es el plan original; los puntos sobre pancartas con texto ya no
aplican.

## Precios

| Qué | Modelo | Coste |
|---|---|---|
| Imagen 16:9, 2k, calidad alta | `gpt_image_2_6` | 2 créditos |
| Vídeo 1080p sin audio | `magi_2` | 2,5 créditos/s (5 s = 12,5) |
| Vídeo 720p sin audio | `seedance_2_5` | 7 créditos/s (5 s = 35) |
| Vídeo 1080p sin audio | `seedance_2_5` | 16 créditos/s (5 s = 80) |
| Borrador 480p | `seedance_2_5` (draft) | 3 créditos/s (5 s = 15) |

El vídeo dura 174 s. Generado entero costaría 435 créditos con MAGI-2,
1.218 con Seedance 720p y 2.784 con Seedance 1080p. Ninguno cabe en el saldo.

## Enfoque propuesto

1. **Los terminales no se generan.** Un modelo de vídeo no escribe texto
   legible ni exacto. T1–T6 se graban de verdad (T5a y T6 con
   `print_gates.py`) y se montan sobre las pantallas flotantes en la edición.
2. **Una imagen clave por plano** (`gpt_image_2_6`, que sí escribe bien el
   texto de las pancartas): 14 imágenes, unos 28 créditos. Fijan el espacio,
   las pancartas y el color antes de gastar en vídeo.
3. **Vídeo generado solo donde hay movimiento** (`magi_2`, 1080p, desde la
   imagen clave):
   - planos 1–5 (27 s) y 12–14 (15 s): 42 s, 105 créditos;
   - cuatro momentos de 5 s: la bóveda se cierra (plano 8), el candidato
     cruza los gates (9), la fianza sale (10), la bóveda se abre (11):
     20 s, 50 créditos.
4. **Planos 6–11 fuera de esos momentos** (unos 110 s): imagen clave fija con
   un zoom lento en la edición y el terminal grabado encima.

Total estimado: **unos 183 créditos** de 219,6. Quedan unos 36 para repetir
dos o tres tomas. La locución y la música no están presupuestadas todavía.

## Orden

1. Prueba (14,5 créditos): imagen clave del plano 5 y un clip de 5 s con
   MAGI-2 a partir de ella. Decide el estilo y si MAGI-2 basta.
2. Si vale: las 13 imágenes clave restantes (26 créditos). Revisión.
3. Clips de los planos 1–5 y 12–14 (92,5 créditos más).
4. Los cuatro momentos de los planos 8–11 (50 créditos).
5. Grabación de terminales, locución y montaje.
