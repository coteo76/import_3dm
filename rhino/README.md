# Snapshots y vistas guardadas de Rhino → Blender

Esta carpeta contiene el script que se ejecuta **dentro de Rhino 8 o Rhino 9** para
exportar los Snapshots y las vistas guardadas (Named Views) del documento a un
JSON v2 que después lee el importador de Blender.

- **Snapshots** = pasos de animación: solo información de capas y objetos
  (visibilidad y transformaciones), sin cámara.
- **Vistas guardadas** = cámaras: se exportan en `views` con el nombre que
  tienen en Rhino y su cámara.

El importador de Blender crea una cámara estática independiente por cada vista
guardada y anima los objetos entre los frames de los snapshots.

## 1. Exportar snapshots desde Rhino

1. Abre el `.3dm` en Rhino 8 o Rhino 9 de escritorio.
2. **Guarda el documento** y asegúrate de que no queda ningún cambio pendiente.
   El estado guardado del `.3dm` es la referencia para calcular las posiciones
   relativas de los objetos.
3. Ejecuta el script:

   ```text
   _-RunPythonScript "E:\Repositorios\import_3dm\rhino\export_snapshots.py"
   ```

   En Rhino 8/9 con el motor Python 3 (ScriptEditor) también funciona:

   ```text
   _-ScriptEditor _R "E:\Repositorios\import_3dm\rhino\export_snapshots.py"
   ```

   El script es compatible con IronPython 2.7 y con Python 3. También puedes
   arrastrar `export_snapshots.py` sobre la ventana de Rhino o crear un botón
   con ese comando.
4. El script lee las vistas guardadas del documento y recorre todos los
   snapshots: restaura cada uno, lee su estado y al terminar vuelve al estado
   inicial. El resultado se escribe junto al `.3dm` con el mismo nombre base:

   ```text
   modelo.3dm  →  modelo.json
   ```

El script **no guarda el `.3dm`**. Rhino marcará el documento como modificado
porque restaurar snapshots modifica la vista y el estado del documento, pero el
estado inicial se restaura antes de terminar. Si algo falla a mitad, el script
avisa y conviene cerrar el documento sin guardar.

### Qué hace internamente

- Lee las vistas guardadas desde `RhinoDoc.NamedViews` sin modificar la vista
  activa. Cada vista se guarda en `views` con su nombre de Rhino y su cámara
  (posición, ejes, proyección, lente, frustum y tamaño de viewport).
- RhinoCommon solo expone `RhinoDoc.Snapshots.Names`; no hay API para leer el
  contenido de un snapshot. Por eso el script usa el comando scriptable
  `_-Snapshots _Restore` para restaurar cada snapshot y leer después:
  - la visibilidad efectiva y bloqueo de cada objeto;
  - la visibilidad de cada capa;
  - la matriz exacta `InstanceXform` de las referencias de bloque;
  - la transformación de la geometría normal, ajustando una similitud
    (traslación + rotación + escala uniforme) entre puntos de muestra del estado
    base y del snapshot restaurado.
  Los snapshots **no incluyen cámara**.
- Antes de empezar crea un snapshot temporal `__import3dm_export_restore__`, y
  al terminar lo restaura y lo borra.
- Rhino 8/9 puede actualizar la vista de forma asíncrona después de restaurar.
  El script espera hasta que la vista se estabiliza antes de leer el estado
  restaurado.
- Los objetos ocultos o en capas ocultas se consultan por GUID con
  `doc.Objects.FindId`, porque la enumeración normal de Rhino los omite.
- El JSON se escribe primero en un fichero `.tmp` y luego se renombra.

### Formato del JSON (versión 2)

```json
{
  "schema": "import_3dm.snapshots",
  "version": 2,
  "views": [
    { "name": "Camara inicial", "index": 0, "camera": { "...": "..." } }
  ],
  "snapshots": [
    {
      "name": "01 - Inicial",
      "index": 0,
      "layers": { "...": true },
      "objects": { "...": { "visible": true } },
      "warnings": []
    }
  ]
}
```

No hay compatibilidad con la versión 1 anterior: el importador rechaza los JSON
con `version: 1` y también rechaza datos `camera` dentro de un snapshot.

### Limitaciones

- El documento debe estar guardado y sin cambios pendientes (`doc.Modified`
  debe ser falso).
- Los nombres de snapshot que contengan comillas dobles o saltos de línea no se
  pueden restaurar mediante el comando de texto; el script avisa y se detiene.
- La posición de geometría normal se representa como similitud. Si un objeto
  cambia de forma, se deforma o se escala de forma no uniforme entre el estado
  base y un snapshot, el script lo marca como `translation` (solo traslación) y
  añade un aviso. Las referencias de bloque sí usan su matriz exacta.
- Solo se exportan objetos de nivel superior del documento. La geometría
  interna de las definiciones de bloque no se exporta como objetos independientes.
- El orden de los snapshots es el que devuelve `doc.Snapshots.Names`.

## 2. Importar en Blender

Al elegir **File > Import > Rhinoceros 3D (.3dm)** se abre primero el selector
de fichero y después el diálogo de importación:

- **Layers with objects**: capas que contienen objetos, con su ruta completa y
  número de objetos. Todas empiezan marcadas; desmarca las que no quieras.
- **Snapshots**:
  - si no existe `<nombre>.json` junto al `.3dm`, o el JSON no es válido, la
    casilla *Import Snapshots* aparece deshabilitada con el motivo;
  - si el JSON es válido, la casilla está habilitada y desmarcada por defecto;
  - *Frames per Snapshot* está deshabilitado hasta marcar la casilla y vale
    `10` por defecto.

Con snapshots activados se crea:

- **una cámara estática independiente por cada vista guardada de Rhino**, con el
  mismo nombre que la vista de Rhino, en la colección `Named Views` dentro de
  la colección del fichero importado. Las cámaras se leen de `views` en el JSON
  y no se duplican con la importación normal de Named Views del `.3dm`; la
  primera vista se establece como cámara activa;
- un marcador de timeline por snapshot con su nombre, **sin cámara enlazada**;
  las cámaras de las vistas no cambian al recorrer los frames;
- un frame de snapshot cada `x` frames: el snapshot `i` se coloca en
  `1 + i * x` (1, 11, 21… con `x = 10`);
- claves de visibilidad (`hide_viewport` y `hide_render`) con interpolación
  **constante** (son valores booleanos);
- claves de transformación (localización, cuaternión, escala) con interpolación
  **Bezier suave** y asas `AUTO_CLAMPED`, de modo que los objetos se mueven de
  forma continua entre snapshots en lugar de saltar de un frame al siguiente.
  El cuaternión mantiene el signo continuo entre claves para evitar giros por
  el camino largo;
- el rango de escena `1 .. último frame de snapshot` y la cámara activa inicial.

Si no hay vistas guardadas en el JSON, no se crea ninguna cámara y los
marcadores de los snapshots siguen sin cámara enlazada. Reimportar el mismo
fichero con snapshots sustituye las cámaras de vistas, marcadores y animaciones
generadas por snapshots.

`bpy.ops.import_3dm.some_data(filepath=..., ...)` sigue funcionando sin diálogo
para scripts. Opciones nuevas:

```python
bpy.ops.import_3dm.some_data(
    filepath=r"C:\models\scene.3dm",
    import_snapshots=True,
    snapshot_frame_step=10,
    import_layers_filter=True,
    import_selected_layers="<guid-capa-1>\n<guid-capa-2>",
)
```

## 3. Fixtures de prueba

`test/fixtures/snapshots/` contiene dos modelos reales de Rhino 8 y Rhino 9
(`scene_r8.*` y `scene_r9.*`); sus JSON están en formato v2. El generador crea
tres vistas guardadas (`Camara inicial`, `Camara planta`, `Camara final ñ`) y
tres snapshots. Para regenerarlos (se ejecuta en Rhino):

```powershell
$env:IMPORT3DM_FIXTURE_BASE = "E:\Repositorios\import_3dm\test\fixtures\snapshots\scene_r8"
$env:IMPORT3DM_FIXTURE_LOG  = "$env:TEMP\build-fixture-r8.log"
& 'C:\Program Files\Rhino 8\System\Rhino.exe' /nosplash /notemplate `
  /runscript="_-RunPythonScript E:\Repositorios\import_3dm\rhino\build_snapshot_fixture.py"
```

El generador usa `/notemplate`, limpia los objetos de la plantilla, crea el
modelo, guarda tres snapshots, vuelve al snapshot inicial, guarda el `.3dm` y
llama al exportador. El mismo comando con `Rhino 9` y `scene_r9` genera el
fixture de Rhino 9.
