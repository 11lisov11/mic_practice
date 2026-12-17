"""Illustrations only. Simplified envelope models, no manufacturing data for motors."""
from mount import *
import vtk
from vtk.util.numpy_support import vtk_to_numpy
from PIL import Image,ImageDraw,ImageFont
from functools import lru_cache
navy='#253f58';orange='#eb7028';silver='#a7b6c3';black='#25313e';blue='#46738c';white='#f3f6f9'
def rgb(c):return [int(c[i:i+2],16)/255 for i in [1,3,5]]
def render(pieces,direction,width,height):
    scene=vtk.vtkRenderer()
    scene.SetBackground(*rgb(white))
    w=vtk.vtkRenderWindow()
    w.SetOffScreenRendering(1)
    w.SetSize(2*width,2*height)
    w.SetMultiSamples(4)
    w.AddRenderer(scene)
    for shape,color in pieces:
        vs,fs=shape.tessellate(.015,.09)
        pts=vtk.vtkPoints();cells=vtk.vtkCellArray()
        for v in vs:pts.InsertNextPoint(*v.toTuple())
        for f in fs:cells.InsertNextCell(3,f)
        data=vtk.vtkPolyData();data.SetPoints(pts);data.SetPolys(cells)
        cl=vtk.vtkCleanPolyData();cl.SetInputData(data)
        n=vtk.vtkPolyDataNormals();n.SetInputConnection(cl.GetOutputPort());n.SetFeatureAngle(36)
        mapper=vtk.vtkPolyDataMapper();mapper.SetInputConnection(n.GetOutputPort())
        actor=vtk.vtkActor();actor.SetMapper(mapper)
        p=actor.GetProperty();p.SetColor(*rgb(color));p.SetInterpolationToPhong();p.SetAmbient(.26);p.SetDiffuse(.82)
        p.SetSpecular(.16);p.SetSpecularPower(23);scene.AddActor(actor)
    for source,strength in [((-6,-6,9),.84),((3,-3,1),.37),((2,6,6),.63)]:
        light=vtk.vtkLight();light.SetPosition(*source);light.SetIntensity(strength);scene.AddLight(light)
    cam=scene.GetActiveCamera();cam.SetPosition(*direction);cam.SetViewUp(0,0,1);cam.ParallelProjectionOn()
    scene.ResetCamera();w.Render()
    buf=vtk.vtkWindowToImageFilter();buf.SetInput(w);buf.ReadFrontBufferOff();buf.Update()
    im=vtk_to_numpy(buf.GetOutput().GetPointData().GetScalars()).reshape(2*height,2*width,3)[::-1].copy()
    w.Finalize()
    yy,xx=np.where(np.any(im!=im[0,0],axis=2))
    im=Image.fromarray(im).crop((xx.min(),yy.min(),xx.max()+1,yy.max()+1))
    im.thumbnail((width,height),Image.Resampling.LANCZOS)
    return im


