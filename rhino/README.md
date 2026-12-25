# Snapshots de Rhino → Blender

Esta carpeta contiene el script que se ejecuta **dentro de Rhino 8 o Rhino 9** para
exportar los Snapshots del documento a un JSON que después lee el importador de
Blender.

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
4. El script recorre todos los snapshots, restaura cada uno, lee su estado y al
   terminar vuelve al estado inicial. El resultado se escribe junto al `.3dm`
   con el mismo nombre base:

   ```text
   modelo.3dm  →  modelo.json
   ```

El script **no guarda el `.3dm`**. Rhino marcará el documento como modificado
porque restaurar snapshots modifica la vista y el estado del documento, pero el
estado inicial se restaura antes de terminar. Si algo falla a mitad, el script
avisa y conviene cerrar el documento sin guardar.

### Qué hace internamente

- RhinoCommon solo expone `RhinoDoc.Snapshots.Names`; no hay API para leer el
  contenido de un snapshot. Por eso el script usa el comando scriptable
  `_-Snapshots _Restore` para restaurar cada snapshot y leer después:
  - la cámara de la vista activa (posición, ejes, proyección, lente, frustum);
  - la visibilidad efectiva y bloqueo de cada objeto;
  - la visibilidad de cada capa;
  - la matriz exacta `InstanceXform` de las referencias de bloque;
  - la transformación de la geometría normal, ajustando una similitud
    (traslación + rotación + escala uniforme) entre puntos de muestra del estado
    base y del snapshot restaurado.
- Antes de empezar crea un snapshot temporal `__import3dm_export_restore__`, y
  al terminar lo restaura y lo borra.
- Rhino 8/9 puede actualizar la vista de forma asíncrona después de restaurar.
  El script espera hasta que la vista se estabiliza antes de leer la cámara.
- Los objetos ocultos o en capas ocultas se consultan por GUID con
  `doc.Objects.FindId`, porque la enumeración normal de Rhino los omite.
- El JSON se escribe primero en un fichero `.tmp` y luego se renombra.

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

- **una cámara independiente por snapshot** (no una cámara animada); cada una se
  enlaza mediante un marcador de timeline en su frame;
- un frame de snapshot cada `x` frames: el snapshot `i` se coloca en
  `1 + i * x` (1, 11, 21… con `x = 10`);
- claves de visibilidad (`hide_viewport` y `hide_render`) y de transformación
  (localización, cuaternión, escala) en cada frame de snapshot, con interpolación
  **constante** para que el estado se mantenga hasta el siguiente snapshot;
- el rango de escena `1 .. último frame de snapshot` y la cámara activa inicial.

Las cámaras se guardan en la colección `Snapshot Cameras` dentro de la colección
del fichero importado. Reimportar el mismo fichero con snapshots sustituye las
cámaras, marcadores y animaciones generadas por snapshots.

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

`test/fixtures/snapshots/` contiene dos modelos reales exportados con Rhino 8 y
Rhino 9 (`scene_r8.*` y `scene_r9.*`). Para regenerarlos:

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
