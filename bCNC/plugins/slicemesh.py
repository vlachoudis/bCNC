# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka

import os

import os.path

import meshcut

import bply
import bstl

from GCode import Block
from ToolsPage import Plugin
from Utils import N_

__author__ = "@harvie Tomas Mudrunka"
# __email__  = ""

__name__ = _("slicemesh")
__version__ = "0.0.7"


class Tool(Plugin):
    __doc__ = _(
        """STL/PLY Slicer"""
    )  # <<< This comment will be show as tooltip for the ribbon button

    def __init__(self, master):
        Plugin.__init__(self, master, N_("Slice Mesh"))
        # Helical_Descent: is the name of the plugin show in the tool ribbon button
        self.icon = "mesh"  # <<< This is the name of file used as icon for the ribbon button. It will be search in the "icons" subfolder
        self.group = "CAM"  # <<< This is the name of group that plugin belongs
        self.order = 190
        # Here we are creating the widgets presented to the user inside the plugin
        # Name, Type , Default value, Description
        self.variables = [  # <<< Define a list of components for the GUI
            (
                "name",
                "db",
                "",
                _("Name"),
            ),  # used to store plugin settings in the internal database
            ("file", "file", "",
             _(".STL/.PLY file to slice"), "What file to slice"),
            (
                "flat",
                "bool",
                True,
                _("Get flat slice"),
                "Pack all slices into single Z height?",
            ),
            ("cam3d", "bool", False,
             _("3D slice (devel)"), "This is just for testing"),
            ("faceup", "Z,-Z,X,-X,Y,-Y", "Z", _("Flip upwards"),
             "Which face goes up?"),
            (
                "scale",
                "float",
                1,
                _("scale factor"),
                "Size will be multiplied by this factor",
            ),
            ("zoff", "mm", 0, _("z offset"),
             "This will be added to Z"),
            (
                "zstep",
                "mm",
                0.1,
                _("layer height (0 = only single zmin)"),
                "Distance between layers of slices",
            ),
            ("zmin", "mm", -1, _("minimum Z height"),
             "Height to start slicing"),
            ("zmax", "mm", 1, _("maximum Z height"),
             "Height to stop slicing"),
        ]
        self.buttons.append(
            "exe"
        )  # <<< This is the button added at bottom to call the execute method below
        self.help = """This plugin can slice meshes
#mesh

Currently it supports following formats:
STL (Binary and ASCII)
PLY (Binary and ASCII)

You can use external software to edit and convert meshes to desired format.
It can also help you to visually inspect your meshes before slicing.
Example of useful free software for working with meshes is called "MeshLab".

Also bCNC lacks proper 3D CAM features, so you can only apply 2D CAM operations on resulting slices.
Also note you can export resulting slices to DXF and SVG if needed.
"""

    # ----------------------------------------------------------------------
    # This method is executed when user presses the plugin execute button
    # ----------------------------------------------------------------------
    def execute(self, app):
        self.app = app
        file = self["file"]
        zstep = float(self["zstep"])
        zmin = float(self["zmin"])
        zmax = float(self["zmax"])
        flat = self["flat"]
        faceup = self["faceup"]
        scale = float(self["scale"])
        zoff = float(self["zoff"])
        cam3d = self["cam3d"]

        zout = None
        if flat:
            zout = 0

        blocks = []

        # Load mesh
        self.app.setStatus(_("Loading mesh: {}").format(file), True)
        verts, faces = self.loadMesh(file)

        # Rotate/flip mesh
        if faceup == "Z":
            pass
        elif faceup == "-Z":
            self.transformMesh(verts, 2, 2, -1, -1)
        elif faceup == "X":
            self.transformMesh(verts, 2, 0, 1, 1)
        elif faceup == "-X":
            self.transformMesh(verts, 2, 0, 1, -1)
        elif faceup == "Y":
            self.transformMesh(verts, 2, 1, 1, 1)
        elif faceup == "-Y":
            self.transformMesh(verts, 2, 1, 1, -1)

        if scale != 1 or zoff != 0:
            # FIXME: maybe use some numpy magic like verts = verts*scale ?
            for vert in verts:
                vert[0], vert[1], vert[2] = (
                    vert[0] * scale,
                    vert[1] * scale,
                    (vert[2] * scale) + zoff,
                )

        axes = ["z"]
        if cam3d:
            axes = ["x", "y", "z"]

        # Slice
        for axis in axes:
            if zstep <= 0:
                # cut only single layer if zstep <= 0
                zmax = zmin
                zstep = 1
            # make sure zmin<zmax
            zmin, zmax = min(zmin, zmax), max(zmin, zmax)
            # loop over multiple layers if zstep > 0
            z = zmax
            while z >= zmin:
                self.app.setStatus(
                    _("Slicing {} {:f} in {:f} -> "
                      + "{:f} of {}").format(axis, z, zmin, zmax, file),
                    True,
                )
                block = self.slice(verts, faces, z, zout, axis)
                if block is not None:
                    blocks.append(block)
                z -= abs(zstep)

        # Insert blocks to bCNC
        active = app.activeBlock()
        app.gcode.insBlocks(
            active, blocks, "Mesh sliced"
        )  # <<< insert blocks over active block in the editor
        app.refresh()  # <<< refresh editor
        app.setStatus(_("Mesh sliced"))  # <<< feed back result

    def loadMesh(self, file):
        # Decide on filetype
        fn, fext = os.path.splitext(file)
        fext = fext.upper()

        if fext == ".STL":
            verts, faces = self.load_stl(file)
        elif fext == ".PLY":
            with open(file, "rb") as f:
                verts, faces, _ = bply.load_ply(f)
        else:
            print("unknown file extension", fext)
            return None

        return verts, faces

    # Rotate or flip mesh
    def transformMesh(self, verts, a, b=0, ia=1, ib=1):
        # FIXME: use numpy vectorization?
        for vert in verts:
            vert[a], vert[b] = ia * vert[b], ib * vert[a]

    def slice(self, verts, faces, z, zout=None, axis="z"):
        tags = "[slice]"
        if axis == "z":
            tags = f"[slice,minz:{float(z):f}]"
        block = Block(f"slice {axis}{float(z):f} {tags}")

        # FIXME: slice along different axes
        if axis == "x":
            plane_orig = (z, 0, 0)
            plane_norm = (1, 0, 0)
        elif axis == "y":
            plane_orig = (0, z, 0)
            plane_norm = (0, 1, 0)
        else:
            plane_orig = (0, 0, z)  # z height to slice
            plane_norm = (0, 0, 1)

        # Crosscut
        contours = meshcut.cross_section(verts, faces, plane_orig, plane_norm)

        # Flatten contours
        if zout is not None:
            for contour in contours:
                for segment in contour:
                    segment[2] = zout

        # Contours to G-code
        for contour in contours:
            gtype = 0
            for segment in contour:
                block.append(
                    f"g{gtype} x{segment[0]:f} y{segment[1]:f} z{segment[2]:f}"
                )
                gtype = 1
            block.append(
                f"g1 x{contour[0][0]:f} y{contour[0][1]:f} z{contour[0][2]:f}"
            )  # Close shape
            block.append("( ---------- cut-here ---------- )")
        if block:
            del block[-1]

        if not block:
            block = None
        return block

    def load_stl(self, stl_fname):
        with open(stl_fname, "rb") as f:
            verts, faces = bstl.load_stl(f)
        verts, faces = meshcut.merge_close_vertices(verts, faces)
        return verts, faces
