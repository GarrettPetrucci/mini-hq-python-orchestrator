"""Shared geometry and Pillow renderer; no animation or continuous redraw."""
from dataclasses import dataclass
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


@dataclass(frozen=True)
class Fit:
    width: int
    height: int
    x: int
    y: int
    scale_x: float
    scale_y: float


def fit_image(source, viewport):
    sw, sh = source
    vw, vh = viewport
    scale = min(max(1, vw) / sw, max(1, vh) / sh)
    width, height = max(1, round(sw * scale)), max(1, round(sh * scale))
    return Fit(width, height, (vw-width)//2, (vh-height)//2, width/sw, height/sh)


def tv_box(config, image_size):
    return configured_box(config,'tv_screen',image_size)


def configured_box(config,key,image_size):
    reference = config['reference_size']
    return tuple(round(value * image_size[i % 2] / reference[i % 2])
                 for i, value in enumerate(config[key]))


def tv_hit(config, source_size, viewport, x, y):
    return hotspot_hit(config,'tv_screen',source_size,viewport,x,y)


def hotspot_hit(config,key,source_size,viewport,x,y):
    fit = fit_image(source_size, viewport)
    x1,y1,x2,y2=configured_box(config,key,(fit.width,fit.height))
    return fit.x+x1<=x<=fit.x+x2 and fit.y+y1<=y<=fit.y+y2


def tv_lines(store, workflows):
    runs = store.recent()
    active = next((r for r in runs if r['state'] in ('RUNNING', 'QUEUED', 'WAITING_FOR_DEPENDENCY', 'APPROVAL_REQUIRED')), None)
    latest = active or (runs[0] if runs else None)
    if latest:
        from .monitoring import progress_label
        name = next(w['name'] for w in workflows if w['id'] == latest['workflow'])
        import json
        parameters = json.loads(latest['parameters'])
        return [f"{'DEMO' if latest['mode']=='demo' else 'READ ONLY'} | {name.upper()}",
                f"{parameters['season']}  WEEK {parameters['week']}  {latest['state']}",
                f"{progress_label(latest)}  {latest['message']}", 'CLICK TV FOR OPERATIONS']
    return ['MINI HQ | ONLINE', 'Consensus Rankings - IDLE', 'Injury Reports - IDLE', 'Website Publisher - IDLE']


class RoomRenderer:
    def __init__(self, root, config):
        self.config = config
        with Image.open(Path(root)/config['background']) as source:
            self.original = source.convert('RGB')
        self.objects=[]
        self.desks={}
        self.cushions={}
        self.laptops={}
        for entry in config.get('scene_objects',[]):
            self.objects.append((entry,self._prop(root,entry)))
        assets=config.get('workstation_assets')
        for name,station in config.get('small_abby',{}).get('workstations',{}).items():
            if assets:
                # Each station translates shared props with optional local overrides.
                # Approved artwork remains unchanged; all props
                # stay separate from the source room and from employee occupancy.
                for kind,collection in (('desk',self.desks),('cushion',self.cushions),('laptop',self.laptops)):
                    template=assets['cushions'][station['cushion']] if kind=='cushion' else assets[kind]
                    template=dict(template,**station.get('props',{}).get(kind,{}))
                    entry=dict(template,box=[v+station['origin'][i%2] for i,v in enumerate(template['box'])])
                    collection[name]=(entry,self._prop(root,entry))
            else:
                self.laptops[name]=(station['laptop'],self._prop(root,station['laptop']))
        # Fixed layer order also keeps all six laptops visible while Abby wanders.
        self.objects.extend(self.desks.values())
        self.objects.extend(self.cushions.values())
        self.objects.extend(self.laptops.values())
        self.cached_size=None
        self.cached_room=None
        self.prop_cache={}

    @staticmethod
    def _prop(root,entry):
        with Image.open(Path(root)/entry['image']) as image:
            return image.convert('RGBA').crop(entry['crop'])

    def _paste_prop(self,room,entry,image):
        box=tuple(round(v*room.size[i%2]/self.config['reference_size'][i%2]) for i,v in enumerate(entry['box']))
        size=max(1,box[2]-box[0]),max(1,box[3]-box[1])
        key=entry['image'],tuple(entry['crop']),size
        if key not in self.prop_cache:self.prop_cache[key]=image.resize(size,Image.Resampling.NEAREST)
        prop=self.prop_cache[key];room.paste(prop,box[:2],prop)

    def render(self, viewport, lines, period=None, animation_frame=0,workstation=None):
        # A copy is composited in memory; approved source PNG is never saved or changed.
        fit = fit_image(self.original.size, viewport)
        if self.cached_size != (fit.width,fit.height):
            self.prop_cache.clear()
            self.cached_room=self.original.resize((fit.width,fit.height),Image.Resampling.NEAREST)
            for entry,image in self.objects:self._paste_prop(self.cached_room,entry,image)
            self.cached_size=(fit.width,fit.height)
        room = self.cached_room.copy()
        # Laptops are cached static props; workstation occupancy has no visual effect.
        box = tv_box(self.config, room.size)
        x1, y1, x2, y2 = box
        overlay = Image.new('RGB', (max(1,x2-x1), max(1,y2-y1)), '#101c29')
        draw = ImageDraw.Draw(overlay)
        scale = min(fit.scale_x, fit.scale_y)
        try:
            font = ImageFont.truetype('segoeui.ttf', max(6, round(14*scale)))
            title_font = ImageFont.truetype('seguisb.ttf', max(7, round(16*scale)))
        except OSError:
            font = title_font = ImageFont.load_default()
        if isinstance(lines,dict):
            self._operations_tv(overlay,lines,font,title_font,scale,animation_frame)
            lines=[]
        for index, line in enumerate(lines[:4]):
            chosen = title_font if index == 0 else font
            text = line
            padding = max(2, round(6*scale))
            while text and draw.textlength(text, font=chosen) > overlay.width-2*padding:
                text = text[:-1]
            if text != line:
                text = text[:-2] + '..'
            draw.text((padding, max(1,round(5*scale))+index*(overlay.height//4)), text, font=chosen,
                      fill='#8ee8cc' if index == 0 else '#dce8f2')
        room.paste(overlay, box[:2])
        if period and self.config.get('period_nameplate'):
            nx1,ny1,nx2,ny2=configured_box(self.config,'period_nameplate',room.size)
            plate=Image.new('RGB',(max(1,nx2-nx1),max(1,ny2-ny1)),'#111d25')
            pd=ImageDraw.Draw(plate)
            text=f"{int(period['season'])} · WEEK {int(period['week']):02d}"
            try:
                pf=ImageFont.truetype('consolab.ttf',max(6,round(17*scale)))
            except OSError:
                pf=font
            bounds=pd.textbbox((0,0),text,font=pf)
            pd.text(((plate.width-pd.textlength(text,font=pf))/2,(plate.height-(bounds[3]-bounds[1]))/2-bounds[1]),text,font=pf,fill='#b4f8df')
            room.paste(plate,(nx1,ny1))
        frame = Image.new('RGB', viewport, '#0a111c')
        frame.paste(room, (fit.x, fit.y))
        return frame

    @staticmethod
    def _operations_tv(overlay,model,font,title_font,scale,animation_frame):
        draw=ImageDraw.Draw(overlay)
        pad=max(2,round(overlay.height*.06))
        color='#ff9e98' if model.get('kind')=='attention' else '#89e0c2' if model.get('kind')=='success' else '#efbc77'
        def face(size,bold=False):
            try:return ImageFont.truetype('seguisb.ttf' if bold else 'segoeui.ttf',max(6,size))
            except OSError:return ImageFont.load_default()
        values=[(model.get('header','MINI HQ'),color,True),(model.get('line','Loading activity'),'#dbe7ef',False),(model.get('footer','Click: Activity Center'),'#a0b6c7',False)]
        height=max(1,(overlay.height-2*pad)//3)
        for index,(value,fill,bold) in enumerate(values):
            size=max(6,int(height*(.86 if bold else .75)))
            chosen=face(size,bold)
            while size>6 and draw.textlength(value,font=chosen)>overlay.width-2*pad:size-=1;chosen=face(size,bold)
            text=value
            while text and draw.textlength(text,font=chosen)>overlay.width-2*pad:text=text[:-1]
            if text!=value and len(text)>2:text=text[:-1]+'…'
            draw.text((pad,pad+index*height),text,font=chosen,fill=fill)
        draw.rectangle((0,0,overlay.width-1,overlay.height-1),outline='#34414c')
        opacity=model.get('fade',1)
        if opacity<1:overlay.paste(Image.blend(Image.new('RGB',overlay.size,'#101c29'),overlay,opacity))
