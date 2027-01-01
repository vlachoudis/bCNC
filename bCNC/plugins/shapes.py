#!/usr/bin/python
# -*- coding: ascii -*-

# Author: @harvie Tomas Mudrunka
# Date: 7 july 2018

__author__ = "@mariobasz Mario Basz"
__email__  = "mariob_1960@yahoo.com.ar"

__name__ = _("Shapes")
__version__ = "0.1.32"

#import numpy as np
#import math
import os.path
import re
from GCode import Block
from ToolsPage import Plugin
from math import pi, sqrt, sin, cos, asin, acos, atan2, hypot, degrees, radians, copysign, fmod
from bpath import EPS,eq,Path, Segment
from bmath import Vector
from copy import deepcopy
import time

class Tool(Plugin):
	__doc__ = _("""Intersections by sectors of many shapes""")			#<<< This comment will be show as tooltip for the ribbon button
	def __init__(self, master):
		Plugin.__init__(self, master,"Shapes")
		#Helical_Descent: is the name of the plugin show in the tool ribbon button
		self.icon = "union"			#<<< This is the name of file used as icon for the ribbon button. It will be search in the "icons" subfolder
		self.group = "Development"#"CAM"	#<<< This is the name of group that plugin belongs
#		self.oneshot = True
		#Here we are creating the widgets presented to the user inside the plugin
		#Name, Type , Default value, Description
#		self.variables = [			#<<< Define a list of components for the GUI
#			("name"    ,    "db" ,    "", _("Name")),							#used to store plugin settings in the internal database
#		]
		self.buttons.append("exe")  #<<< This is the button added at bottom to call the execute method below

	# ----------------------------------------------------------------------
	# This method is executed when user presses the plugin execute button
	# ----------------------------------------------------------------------
		self.variables = [
			("name",         "db" ,    "", _("Name")),
			("selectAll", "bool" , True, _("Select All Blocks")),
			("operation","intersection,solid,difference,implotion,clear intersection,raster,raster clear out,raster clear in,frame","solid", _("Shapes Operation")),
            ("", "sep", "", _("implotion & raster")),
			("endmill", "float" , 0.70, _("end mill")),
            ("", "sep", "", _("implotion")),
			("offset2", "float" , 0.0, _("aditional offset distance")),
            ("", "sep", "", _("raster")),
			("stepover",   "int" , 40, _("Stepover %")),
			("margins",   "float" , 1.50, _("Frame free margins")),
	#		("flatten", "bool" , True, _("Frame flatten")),
	#		("flattenClear", "bool" , True, _("Frame flatten clear")),

		]
	def execute(self, app):
		initial_time = time.time()
		paths_newbase= self.shapes_operation(app)
		if paths_newbase:
			self.to_block(app,paths_newbase)
		end_time = time.time()
		print ( "time", end_time- initial_time)
#-------------------------------------------------------------
	def shapes_operation(self,app):
		paths = []
		paths_base = []
		paths_isl = []
		selectAll=self["selectAll"]
		operation=self["operation"]
		endmill =self["endmill"]
		offset2 =self["offset2"]
		if offset2=="":offset2=0
		stepover=self["stepover"]
		margins=self["margins"]
#		flatten=self["flatten"]
#		flattenClear=self["flattenClear"]

		if selectAll:
			app.editor.selectAll()

		for bid in app.editor.getSelectedBlocks():
#			print("bid",bid)
#			print(app.gcode[bid].name())
			if app.gcode[bid].name() != 'Header' and app.gcode[bid].name() != 'Footer':
				if operation=="difference" or operation=="clear intersection":
					if app.gcode[bid].operationTest('island'):
						paths_isl.extend(app.gcode.toPath(bid))
					else:
						paths_base.extend(app.gcode.toPath(bid))

				else: 
					paths.extend(app.gcode.toPath(bid))
		if not paths:
			return
		if operation=="difference": 
			paths_newbase = self.shapes_difference(paths_base,paths_isl,operation)[0]
		elif operation=="clear intersection":
			paths_newbase = self.shapes_difference(paths_base,paths_isl,operation)[1]
		elif operation=="solid": 
			paths_newbase = self.shapes_intersects(paths,endmill,offset2,operation)[0]
		elif operation=="intersection":
			paths_newbase = self.shapes_intersects(paths,endmill,offset2,operation)[1]
		elif operation=="implotion":
			paths_newbase = self.shapes_intersects(paths,endmill,offset2,operation)[2]
		elif operation=="frame":
			paths_newbase = self.shapes_raster_clear(paths,margins,endmill,stepover,operation)[0]
		elif operation=="raster": 
			paths_newbase = self.shapes_raster_clear(paths,margins,endmill,stepover,operation)[1]
		elif operation=="raster clear out": 
			paths_newbase = self.shapes_raster_clear(paths,margins,endmill,stepover,operation)[2]
		elif operation=="raster clear in": 
			paths_newbase = self.shapes_raster_clear(paths,margins,endmill,stepover,operation)[3]
		else:
			paths_newbase=[]
		return paths_newbase
#-------------------------------------------------------------
	def to_block(self, app, paths_newbase):
		blocks  = []
		for shape in paths_newbase:
			name= shape.name
#			block = Block(str(operation))
			block = Block(name)
			block.extend(app.gcode.fromPath(shape))
			blocks.append(block)

		app.gcode.insBlocks(999, blocks) #<<< insert blocks over active block in the editor
		app.refresh()                                                              #<<< refresh editor
		app.setStatus(_("Generated: shapes operations"))                           #<<< feed back result

#-------------------------------------------------------------
	def roundV(self,A,digits=7):
		return Vector(round(A[0],digits),round(A[1],digits))
#-------------------------------------------------------------
#===============================================================================================
	def shapes_raster_clear (self,paths,margins,endmill,stepover,operation=None):
		paths_frame=[]
		paths_raster = []
		paths_clear = []
		paths_paint = []
		if endmill:
			offset=endmill/2.0
		if stepover:
			stepover=stepover/100.0
		if operation =="raster clear in":
			margins=offset*stepover-0.0005
		add=margins
		add+=offset
#		print("margins",margins)
#		print("offset",offset)
#		print("add",add)
		newpath_frame=Path("frame bit "+str(offset)+" margins "+ str(margins))
		newpath_raster=Path("raster "+str(offset))
		newpath_clear=Path("raster out bit"+str(offset))
		newpath_paint=Path("raster in bit "+str(offset))

		minx,miny,maxx,maxy=paths[0].bbox()[0],paths[0].bbox()[1],paths[0].bbox()[2],paths[0].bbox()[3]
		#frame
		for path in paths:
			minx,miny,maxx,maxy=min(minx,path.bbox()[0]),min(miny,path.bbox()[1]),max(maxx,path.bbox()[2]),max(maxy,path.bbox()[3])
#		print("minx",minx)
		minx-=add
#		print("minx",minx)
		miny-=add
		maxx+=add
		maxy+=add
		newpath_frame.append(Segment(Segment.LINE,Vector([minx,miny]),Vector([minx,maxy])))
		newpath_frame.append(Segment(Segment.LINE,Vector([minx,maxy]),Vector([maxx,maxy])))
		newpath_frame.append(Segment(Segment.LINE,Vector([maxx,maxy]),Vector([maxx,miny])))
		newpath_frame.append(Segment(Segment.LINE,Vector([maxx,miny]),Vector([minx,miny])))
		newpath_frame=newpath_frame.split2contours()
		paths_frame.extend(newpath_frame)

		#generate raster
		minx+=offset
		miny+=offset
		maxx-=offset
		maxy-=offset
		if stepover:
			offset*=stepover*2
#		else: stepover=0.40
		steps=round((maxy-miny)/offset)
		step=(maxy-miny)/steps
		hy=maxy
		from_min=True
		i=0
		while i<=steps:
			A=Vector([int(from_min)*minx+int(not from_min)*maxx,hy])
			B=Vector([int(not from_min)*minx+int(from_min)*maxx,hy])
			newpath_raster.append(Segment(Segment.LINE,A,B))
			if i<steps:
				newpath_raster.append(Segment(Segment.LINE,B,B+[0,-step]))
			from_min= not from_min
			hy-=step
			i+=1
		newpath=deepcopy(newpath_raster)
		newpath=newpath.split2contours()
		paths_raster.extend(newpath)

		# clear and paint
		if operation == "raster clear out" or operation == "raster clear in":
			base=newpath_raster
			j=0
			for island in paths:
				print("          ISLAND", j)
				j+=1
				base.intersectPath(island,0)
			for seg in base:
				if not seg._inside:
					newpath_clear.append(seg)
				elif seg._inside:
					newpath_paint.append(seg)
		newpath_clear=newpath_clear.split2contours()
		paths_clear.extend(newpath_clear)
		newpath_paint=newpath_paint.split2contours()
		paths_paint.extend(newpath_paint)

		return paths_frame,paths_raster,paths_clear,paths_paint
#===============================================================================================
	def shapes_difference (self,paths_base,paths_isl,operation=None):
		paths_difference = []
		paths_clear = []
		newbase_difference=Path("difference")
		newbase_clear=Path("clear")
		for base in paths_base:
			basebox=base.bbox()
			for island in paths_isl:
				islandbox=island.bbox()
				if islandbox[0] > basebox[2] or islandbox[1] > basebox[3] or islandbox[2] < basebox[0] or islandbox[3] < basebox[1]:
					continue
				base.intersectPath(island,0)
				island.intersectPath(base,0)
				for seg in island:
					if seg._inside:
						newbase_difference.append(seg)
			for seg in base:
				if not seg._inside:
					newbase_difference.append(seg)
					newbase_clear.append(seg)

		newbase_difference=newbase_difference.split2contours()
		paths_difference.extend(newbase_difference)
		
		newbase_clear=newbase_clear.split2contours()
		paths_clear.extend(newbase_clear)

		return paths_difference, paths_clear
#===============================================================================================
	def shapes_intersects(self,paths,endmill=None,offset2=0,operation=None):
		if endmill=="": endmill=0
		offset=endmill/2.0
		offset2+=offset
		initial_time=time.time()
		paths_solid = []
		paths_intersection = []
		paths_implotion = []
		paths_clear = []
		junction=[]
		newbase_solid=Path("solid")
		newbase_intersection=Path("intersection")
		newbase_implotion=Path("implotion")
		t_junction = Segment.CW #if offset < 0 else Segment.CCW

		for i in range(0,len(paths)):
			newbase_clear=Path("clear intersections")
			base = paths[i]
			base.directionSet(1)
			basebox=base.bbox()
			print("BASE",i)
			for j in range(i+1,len(paths)):
				island = paths[j]
				island.directionSet(1)
				islandbox=island.bbox()
				if islandbox[0] > basebox[2] or islandbox[1] > basebox[3] or islandbox[2] < basebox[0] or islandbox[3] < basebox[1]:
					continue
				base.intersectPath(island,j)
				island.intersectPath(base,i)
				print("          ISLAND", j)
			
			#base
				#--------------------------------------------------------------------------------------
				# needed to implotion
				#--------------------------------------------------------------------------------------
				for m, seg in enumerate(base):
					prev_seg = base[(m-1)]
					if m<len(base) -1:
						next_seg = base[(m+1)]
					else:
						next_seg=base[0]

					if seg._inside == [j]:
						newbase_intersection.append(seg)
					# implotion base --------------------------------------------------------------------
						Op= prev_seg.orthogonalEnd()
						Os= seg.orthogonalStart()
						Ops = Os - Op
						Oe= seg.orthogonalEnd()
						On= next_seg.orthogonalStart()
						Oen = On - Oe
						off_A = offset2*Os
						off_B = offset2*Oe
						off_N = offset2*On
						# offsets Start End points
						So = seg.A - off_A 			#start offset
						Eo = seg.B - off_B			#end offset 
						Son = next_seg.A - off_N 	#start offset next

						crossp = Os[0] * Op[1] - Os[1] * Op[0]
						dotp = Os[0] * Op[0] + Os[1] * Op[1]

						if (abs(crossp * offset2) > EPS or dotp < 0.0) and crossp * offset2 > 0:
							num= Ops[0] *seg.AB[1] - Ops[1] *seg.AB[0]
							num = num*offset2
							denom = prev_seg.AB[0] *seg.AB[1] - prev_seg.AB[1]*seg.AB[0]
							t= num/denom
							off_A = offset2*Op + t*prev_seg.AB
							So = seg.A - off_A

						#------------------------------------------------------------------------------
						crossn = Oe[0] * On[1] - Oe[1] * On[0]
						dotn = Oe[0] * On[0] + Oe[1] * On[1]

						# implodes toward the inner angle. If it has been linearized, intersecting segments are generated
						# (a path that goes forward-back-forward)
						# Solution adopted: the offset value is adjusted at the poin of intersection.
						# There might be a better solution.
						if (abs(crossn * offset2) > EPS or dotn < 0.0) and crossn * offset2 < 0:
							num= Oen[0] *next_seg.AB[1] - Oen[1] *next_seg.AB[0]
							num = num*offset2
							denom = seg.AB[0] *next_seg.AB[1] - seg.AB[1]*next_seg.AB[0]
							t= num/denom
							#correct off_B
							off_B = offset2*Oe + t*seg.AB
							Eo= seg.B - off_B
						#--------------------------------------------------------------------
						if seg.type==Segment.LINE:
							seg_impl=Segment(Segment.LINE, So, Eo)
						else:
							seg_impl=(Segment(seg.type, So, Eo, seg.C))
						newbase_implotion.append(seg_impl)
#						So=Eo
						#--------------------------------------------------------------------
						# implodes toward the outer angle --> requires splice arc 
						if (abs(crossn * offset2) > EPS or dotn < 0.0) and crossn * offset2 > 0:
							t = Segment.CW if offset2 < 0 else Segment.CCW
							splice=Segment(t, Eo, Son,seg.B)
							newbase_implotion.append(splice)
							#So=Son
#							print("OJO Son base !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!")						
#						if abs(cross) <= EPS:
#							print("COLINEAL",seg)

						# first step junction base - island bit diameter ---------
						#first segment --> junction bit diameter
						if prev_seg._inside != [j]:
							date=[self.roundV(seg.A), None,So]
							junction.append(date)

						#last segment --> junction bit diameter
						if next_seg._inside != [j]:
							date=[self.roundV(seg.B), Eo, None]
							junction.append(date)

			#island	
			#=================================================================================================
				for n, seg in enumerate(island):
					prev_seg = island[(n-1)]
					if n<len(island) -1:
						next_seg = island[(n+1)]
					else:
						next_seg=island[0]
			
					if seg._inside == [i]:
						newbase_intersection.append(seg)
					# implotion island --------------------------------------------------------------------
						Op= prev_seg.orthogonalEnd()
						Os= seg.orthogonalStart()
						Ops = Os - Op
						Oe= seg.orthogonalEnd()
						On= next_seg.orthogonalStart()
						Oen = On - Oe
						off_A = offset2*Os
						off_B = offset2*Oe
						off_N = offset2*On
						# offsets Start End points
						So = seg.A - off_A 			#start offset
						Eo = seg.B - off_B			#end offset 
						Son = next_seg.A - off_N 	#start offset next

						crossp = Os[0] * Op[1] - Os[1] * Op[0]
						dotp = Os[0] * Op[0] + Os[1] * Op[1]

						if (abs(crossp * offset2) > EPS or dotp < 0.0) and crossp * offset2 > 0:
							num= Ops[0] *seg.AB[1] - Ops[1] *seg.AB[0]
							num = num*offset2
							denom = prev_seg.AB[0] *seg.AB[1] - prev_seg.AB[1]*seg.AB[0]
							t= num/denom
							off_A = offset2*Op + t*prev_seg.AB
							So = seg.A - off_A

						#------------------------------------------------------------------------------
						crossn = Oe[0] * On[1] - Oe[1] * On[0]
						dotn = Oe[0] * On[0] + Oe[1] * On[1]

						# implodes toward the inner angle. If it has been linearized, intersecting segments are generated
						# (a path that goes forward-back-forward)
						# Solution adopted: the offset value is adjusted at the poin of intersection.
						# There might be a better solution.
						if (abs(crossn * offset2) > EPS or dotn < 0.0) and crossn * offset2 < 0:
							num= Oen[0] *next_seg.AB[1] - Oen[1] *next_seg.AB[0]
							num = num*offset2
							denom = seg.AB[0] *next_seg.AB[1] - seg.AB[1]*next_seg.AB[0]
							t= num/denom
							#correct off_B
							off_B = offset2*Oe + t*seg.AB
							Eo= seg.B - off_B
						#--------------------------------------------------------------------
						if seg.type==Segment.LINE:
							seg_impl=Segment(Segment.LINE, So, Eo)
						else:
							seg_impl=(Segment(seg.type, So, Eo, seg.C))
						newbase_implotion.append(seg_impl)
#						So=Eo
						#--------------------------------------------------------------------
						# implodes toward the outer angle --> requires splice arc 
						if (abs(crossn * offset2) > EPS or dotn < 0.0) and crossn * offset2 > 0:
							t = Segment.CW if offset2 < 0 else Segment.CCW
							splice=Segment(t, Eo, Son,seg.B)
							newbase_implotion.append(splice)
							#So=Son
#							print("OJO Son island !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!")						
#						if abs(cross) <= EPS:
#							print("COLINEAL",seg)

						# second step junction base - island bit diameter ---------
						#first segment --> junction bit diameter
						if prev_seg._inside != [i]:
							# first offset segment.A
							Os=seg.orthogonalStart()
							off_A = offset2*Os
							So= seg.A - off_A
							lookup ={tuple(self.roundV(seg.A)): So}
							for end in junction:
								center= tuple(end[0])
								if center in lookup:
									end[2]=lookup[center]

						#last segment --> junction bit diameter
						if next_seg._inside != [i]:
							lookup ={tuple(self.roundV(seg.B)): Eo}
							for end in junction:
								center= tuple(end[0])
								if center in lookup:
									end[1]=lookup[center]
			#--------------------------------------------------------------------
			for seg in base: 
				if not seg._inside:
					newbase_solid.append(seg)

					newbase_clear.append(seg)
			newbase_clear=newbase_clear.split2contours()
			paths_clear.extend(newbase_clear)
			print("===============================")
#		crosspoints[:] = [vec for _, _, vec in crosspoints]
		#--------------------------------------------------------------------
		for V in junction:
			if V[1]!=None and V[2]!=None:
	#			arc_junction=Segment(t_junction, V[1], V[2],V[0])

				arc_junction=Segment(Segment.LINE, V[1], V[0])
				newbase_implotion.append(arc_junction)
				arc_junction=Segment(Segment.LINE, V[0], V[2])

	#			arc_junction=Segment(Segment.LINE, V[1], V[2])
				newbase_implotion.append(arc_junction)
		#--------------------------------------------------------------------

		print("1- making solid")
		newbase_solid=newbase_solid.split2contours()
		print("2- making intersection")
		newbase_intersection=newbase_intersection.split2contours()
		print("3- making implotion")
		newbase_implotion.removeZeroLength(abs(offset2) / 100.0)
		newbase_implotion=newbase_implotion.split2contours()

#----------------------------------------------------------------------

		print("4- complete solid")
		paths_solid.extend(newbase_solid)
		print("5- complete intersection")
		paths_intersection.extend(newbase_intersection)
		print("6- complete implotion")
		paths_implotion.extend(newbase_implotion)
#		print("crosspoints", crosspoints)
		return paths_solid,paths_intersection,paths_implotion,paths_clear

