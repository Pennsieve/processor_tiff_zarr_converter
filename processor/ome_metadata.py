"""
Acquisition metadata from a TIFF's OME-XML, for the "pennsieve" block of the
OME-Zarr root attributes, where the image viewer's side panel reads it.

Standard library only, so scripts/patch_zarr_scale.py can use it without pyvips.

Copied: objective (magnification, NA, immersion, make and model), imaging mode,
acquisition date, microscope, detector, per-channel fluorophore and wavelengths,
the image name, the original file names (MBF's SourceFiles), and the software
that wrote the OME-XML. Not copied: MBF's free-text "Info:Name" (often a project
or person's name), its embedded vendor XML, and stage origins.

Fields the file doesn't have are left out, never filled with guesses; the result
is None when nothing useful is found.
"""

import re
import xml.etree.ElementTree as ET

# Where the block goes in the root attributes: attrs[ATTR_KEY][ACQUISITION_KEY]
ATTR_KEY = "pennsieve"
ACQUISITION_KEY = "acquisition"

# OME AcquisitionMode enum -> words for people
ACQUISITION_MODES = {
    "WideField": "Widefield",
    "LaserScanningConfocalMicroscopy": "Laser scanning confocal",
    "SpinningDiskConfocal": "Spinning disk confocal",
    "SlitScanConfocal": "Slit scan confocal",
    "MultiPhotonMicroscopy": "Multiphoton",
    "StructuredIllumination": "Structured illumination",
    "SingleMoleculeImaging": "Single molecule imaging",
    "TotalInternalReflection": "TIRF",
    "FluorescenceLifetime": "Fluorescence lifetime",
    "SpectralImaging": "Spectral imaging",
    "FluorescenceCorrelationSpectroscopy": "FCS",
    "NearFieldScanningOpticalMicroscopy": "NSOM",
    "SecondHarmonicGenerationImaging": "Second harmonic generation",
    "PALM": "PALM",
    "STORM": "STORM",
    "STED": "STED",
    "TIRF": "TIRF",
    "FSM": "FSM",
    "LCM": "LCM",
    "SPIM": "Light sheet (SPIM)",
    "BrightField": "Brightfield",
    "SweptFieldConfocal": "Swept field confocal",
}

# Wavelength units -> nanometers (OME's default unit is nm)
_NM = {"nm": 1.0, "µm": 1e3, "μm": 1e3, "um": 1e3, "pm": 1e-3, "Å": 0.1, "m": 1e9}


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _find(el, name):
    """First descendant (or el itself) with this local tag name, ignoring namespaces."""
    if el is None:
        return None
    for x in el.iter():
        if _local(x.tag) == name:
            return x
    return None


def _children(el, name):
    return [x for x in el if _local(x.tag) == name] if el is not None else []


def _text(s):
    s = (s or "").strip()
    return s or None


def _number(s):
    """Positive float, or None. Integers come back as int (20.000000 -> 20)."""
    try:
        v = float(s)
    except (TypeError, ValueError):
        return None
    if not v > 0:
        return None
    r = round(v, 4)
    return int(r) if r == int(r) else r


def _wavelength_nm(value, unit):
    v = _number(value)
    if v is None:
        return None
    f = _NM.get((unit or "nm").strip())
    if f is None:
        return None
    nm = v * f
    return int(round(nm)) if nm >= 10 else round(nm, 2)


def _join(make, model):
    """Manufacturer + model without repeating the make ("Olympus", "Olympus BX53" -> "Olympus BX53")."""
    make, model = _text(make), _text(model)
    if make and model:
        if make.lower() in model.lower():
            return model
        if model.lower() in make.lower():
            return make
    return " ".join(p for p in (make, model) if p) or None


def _date(s):
    """ISO date-time, trimmed to seconds: '2018-02-06 13:02:25.458' -> '2018-02-06T13:02:25'."""
    s = _text(s)
    if not s:
        return None
    m = re.match(r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}(?::\d{2})?))?", s)
    if not m or m.group(1).startswith(("0001", "1970-01-01")):
        return None
    return m.group(1) + (f"T{m.group(2)}" if m.group(2) else "")


def acquisition_metadata(ome_xml, image_index=0):
    """The acquisition block for one OME Image (the first by default), or None."""
    if not ome_xml or "<OME" not in ome_xml:
        return None
    try:
        root = ET.fromstring(ome_xml)
    except ET.ParseError:
        return None

    images = [x for x in root.iter() if _local(x.tag) == "Image"]
    if not images:
        return None
    image = images[min(image_index, len(images) - 1)]
    out = {}

    name = _text(image.get("Name"))
    if name:
        out["image_name"] = name
    date = _date(getattr(_find(image, "AcquisitionDate"), "text", None))
    if date:
        out["acquisition_date"] = date

    # The image's instrument and objective, by reference when given, else the first one
    instruments = {i.get("ID"): i for i in root.iter() if _local(i.tag) == "Instrument"}
    iref = _find(image, "InstrumentRef")
    instrument = instruments.get(iref.get("ID")) if iref is not None else None
    if instrument is None and instruments:
        instrument = next(iter(instruments.values()))

    if instrument is not None:
        mic = _find(instrument, "Microscope")
        if mic is not None:
            m = _join(mic.get("Manufacturer"), mic.get("Model"))
            if m:
                out["microscope"] = m
            if _text(mic.get("Type")) and mic.get("Type") != "Other":
                out["microscope_type"] = mic.get("Type")

        objectives = {o.get("ID"): o for o in _children(instrument, "Objective")}
        settings = _find(image, "ObjectiveSettings")
        obj = objectives.get(settings.get("ID")) if settings is not None else None
        if obj is None and objectives:
            obj = next(iter(objectives.values()))
        if obj is not None:
            o = {}
            mag = _number(obj.get("NominalMagnification")) or _number(obj.get("CalibratedMagnification"))
            if mag:
                o["magnification"] = mag
            na = _number(obj.get("LensNA"))
            if na:
                o["numerical_aperture"] = na
            imm = _text(obj.get("Immersion"))
            if imm and imm not in ("Other", "Unknown"):
                o["immersion"] = imm
            model = _join(obj.get("Manufacturer"), obj.get("Model"))
            if model:
                o["model"] = model
            if o:
                out["objective"] = o

        detectors = _children(instrument, "Detector")
        if detectors:
            d = _join(detectors[0].get("Manufacturer"), detectors[0].get("Model"))
            if d:
                out["detector"] = d

    pixels = _find(image, "Pixels")
    channels, modes = [], []
    for ch in _children(pixels, "Channel"):
        c = {}
        for key, attr in (("name", "Name"), ("fluor", "Fluor")):
            v = _text(ch.get(attr))
            if v:
                c[key] = v
        for key, attr in (("excitation_nm", "ExcitationWavelength"), ("emission_nm", "EmissionWavelength")):
            v = _wavelength_nm(ch.get(attr), ch.get(attr + "Unit"))
            if v:
                c[key] = v
        channels.append(c)
        mode = ACQUISITION_MODES.get(ch.get("AcquisitionMode") or "")
        if mode and mode not in modes:
            modes.append(mode)
    # Channels are kept only when one has something beyond its name (the name is in omero already)
    if any(set(c) - {"name"} for c in channels):
        out["channels"] = channels
    if modes:
        out["imaging_mode"] = ", ".join(modes)

    # MBF Microfile+ keeps the original file names in its map annotation
    for m in root.iter():
        if _local(m.tag) == "M" and m.get("K") == "Info:SourceFiles" and _text(m.text):
            out["source_files"] = [s.strip() for s in m.text.split(";") if s.strip()]
            break

    # Nothing about the acquisition itself -> no block
    if not set(out) - {"image_name", "source_files"}:
        return None
    creator = _text(root.get("Creator"))
    if creator:
        out["written_by"] = "; ".join(c.strip() for c in creator.split(";;") if c.strip())
    out["from"] = "OME-XML of the source TIFF"
    return out
