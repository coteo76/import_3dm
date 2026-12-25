# MIT License

# Copyright (c) 2018-2024 Nathan Letwory, Joel Putnam, Tom Svilans, Lukas Fertig

# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:

# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.

# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

import fnmatch
import re

from . import utils


def _filter_patterns(layer_filter):
    if not isinstance(layer_filter, str):
        return []
    return [p.strip() for p in re.split(r'[,;]', layer_filter) if p.strip()]


def _normalize_path(path):
    return (path or '').replace('::', '/').replace('\\', '/').lower()


def _layer_matches(layer, patterns):
    name = (layer.Name or '').lower()
    path = _normalize_path(layer.FullPath or layer.Name or '')
    for pattern in patterns:
        pat = _normalize_path(pattern)
        if fnmatch.fnmatchcase(name, pat) or fnmatch.fnmatchcase(path, pat):
            return True
    return False


def resolve_layer_filter(model, layer_filter=None, selected_layer_ids=None):
    """Resolve a layer filter into (object_layer_ids, allowed_ids).

    ``selected_layer_ids`` (an iterable of layer GUID strings) selects exactly
    those layers and is used by the import dialog checklist.

    Otherwise ``layer_filter`` is a comma/semicolon separated string of
    patterns matched case-insensitively against the layer name and full path.
    ``*`` and ``?`` wildcards are supported. Selecting a layer also selects its
    descendants; ancestors are created as container collections so the layer
    hierarchy is preserved.

    Returns ``(None, None)`` when no filter was given (import every layer).
    """
    layers = list(model.Layers)
    by_id = {str(layer.Id): layer for layer in layers}

    if selected_layer_ids is not None:
        wanted = {str(item) for item in selected_layer_ids}
        selected = {str(layer.Id) for layer in layers if str(layer.Id) in wanted}
    else:
        patterns = _filter_patterns(layer_filter)
        if not patterns:
            return None, None
        selected = {str(layer.Id) for layer in layers if _layer_matches(layer, patterns)}

        # Selecting a parent layer includes all nested child layers.
        changed = True
        while changed:
            changed = False
            for layer in layers:
                lid = str(layer.Id)
                if lid not in selected and str(layer.ParentLayerId) in selected:
                    selected.add(lid)
                    changed = True

    # Keep ancestors available as collections, even if only a child matched.
    allowed = set(selected)
    for lid in list(selected):
        parent = str(by_id[lid].ParentLayerId)
        seen = set()
        while parent in by_id and parent not in seen:
            seen.add(parent)
            allowed.add(parent)
            parent = str(by_id[parent].ParentLayerId)

    return selected, allowed


def _find_or_create_layer_container(context, toplayer):
    """Return the "Layers" collection that belongs to this import only."""
    for child in toplayer.children:
        if child.name == "Layers":
            child['rh_kind'] = 'layer_container'
            return child
    layer_col = context.blend_data.collections.new(name="Layers")
    layer_col['rh_kind'] = 'layer_container'
    toplayer.children.link(layer_col)
    return layer_col


def handle_layers(
        context, model, toplayer, layerids, materials, update,
        import_hidden=False, layers_as_empties=False, layer_filter=None,
        selected_layer_ids=None):
    """
    In context read the Rhino layers from model
    then update the layerids dictionary passed in.
    Update materials dictionary with materials created
    for layer color.

    Layer collections are scoped to the top-level collection of the imported
    file, so importing another .3dm never merges its layers into a previous
    import. The returned set contains the layer GUIDs whose objects should be
    imported, or None when no filter is active.
    """
    object_layer_ids, allowed_ids = resolve_layer_filter(model, layer_filter, selected_layer_ids)

    # Setup main container to hold all layer collections for this import.
    layer_col = _find_or_create_layer_container(context, toplayer)

    scope = toplayer.name

    # Build lookup table for LayerTable index from GUID and create a
    # collection (or empty) for each layer.
    for lid, layer in enumerate(model.Layers):
        layer_id = str(layer.Id)
        if allowed_ids is not None and layer_id not in allowed_ids:
            continue
        if not utils.layer_is_visible(layer) and not import_hidden:
            continue
        tags = utils.create_tag_dict(layer.Id, layer.Name, key=f"layer:{scope}:{layer.Id}")
        if layers_as_empties:
            lcol = utils.get_or_create_iddata(context.blend_data.objects, tags, None, use_none=True)
        else:
            lcol = utils.get_or_create_iddata(context.blend_data.collections, tags, None)
        lcol['rh_kind'] = 'layer'
        layerids[layer_id] = (lid, lcol)

    # Second pass so we can link layers to each other.
    for layer in model.Layers:
        layer_id = str(layer.Id)
        if layer_id not in layerids:
            continue
        if str(layer.ParentLayerId) in layerids:
            parentlayer = layerids[str(layer.ParentLayerId)][1]
            try:
                if layers_as_empties:
                    child = layerids[layer_id][1]
                    child.parent = parentlayer
                    layer_col.objects.link(child)
                else:
                    parentlayer.children.link(layerids[layer_id][1])
            except Exception:
                pass
        else:
            try:
                if layers_as_empties:
                    layer_col.objects.link(layerids[layer_id][1])
                else:
                    layer_col.children.link(layerids[layer_id][1])
            except Exception:
                pass

    if object_layer_ids is None:
        return None
    # Hidden layers excluded by import_hidden end up missing from layerids.
    return object_layer_ids & set(layerids.keys())
