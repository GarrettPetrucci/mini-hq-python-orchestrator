"""Visual-only employee movement/animation; no controller, database or job access."""
from collections import deque
import json
import math
import random
from pathlib import Path
from PIL import Image
from .scene import fit_image


class Wanderer:
    def __init__(self, config, rng=None):
        self.config=config
        self.rng=rng or random.Random()
        self.points={name:tuple(point) for name,point in config['waypoints'].items()}
        self.graph={name:[] for name in self.points}
        for first,second in config['edges']:
            self.graph[first].append(second)
            self.graph[second].append(first)
        self.node=config['start']
        self.position=self.points[self.node]
        self.destination=self.node
        self.route=[]
        self.pause=self.rng.uniform(*config['pause_seconds'])
        self.walk_time=0.0
        self.walk_distance=0.0
        # Fail at initialization if an edited destination is disconnected.
        for destination in config['destinations']:
            self.path(self.node,destination)

    def path(self, start, destination):
        pending=deque([(start,[])])
        visited={start}
        while pending:
            node,path=pending.popleft()
            if node==destination:
                return path
            for neighbor in self.graph[node]:
                if neighbor not in visited:
                    visited.add(neighbor)
                    pending.append((neighbor,[*path,neighbor]))
        raise ValueError('Disconnected NPC destination: '+destination)

    @property
    def moving(self):
        return bool(self.route)

    @property
    def bob(self):
        return self.config.get('bob_pixels',0)*math.sin(self.walk_time*math.tau*2) if self.moving else 0.0

    def advance(self, seconds):
        """Bounded visible elapsed time; never catch up after suspend or a UI stall."""
        seconds=min(0.1 if self.route else 0.25,max(0.0,seconds))
        if not self.route:
            self.pause=max(0.0,self.pause-seconds)
            if self.pause>0:
                return
            choices=[name for name in self.config['destinations'] if name!=self.node]
            self.destination=self.rng.choice(choices)
            self.route=self.path(self.node,self.destination)
            return
        self.walk_time+=seconds
        distance=self.config['speed']*seconds
        while self.route and distance>0:
            target=self.points[self.route[0]]
            dx,dy=target[0]-self.position[0],target[1]-self.position[1]
            remaining=math.hypot(dx,dy)
            if remaining<=distance:
                self.walk_distance+=remaining
                self.position=target
                self.node=self.route.pop(0)
                distance-=remaining
            else:
                self.walk_distance+=distance
                self.position=(self.position[0]+dx/remaining*distance,self.position[1]+dy/remaining*distance)
                distance=0
        if not self.route:
            self.pause=self.rng.uniform(*self.config['pause_seconds'])
            self.walk_time=0.0


class Employee(Wanderer):
    """Existing cosmetic activity loop; work is standing west on a cushion."""

    def __init__(self, config, rng=None):
        super().__init__(config, rng)
        self.state='stand_idle'
        self.animation_time=0.0
        self.direction='south'
        self.timer=self.pause
        self.activities=[]
        self.destinations=[config['assigned_workstation'] if name in config['workstations'] else name
                           for name in config['destinations']]

    @property
    def animation_state(self):
        if self.state=='happy':return 'happy'
        return ('walk_' if self.moving else 'idle_')+self.direction

    @property
    def walk_phase(self):
        return self.walk_distance/self.config.get('walk_cycle_distance',40)

    @property
    def workstation(self):
        return self.node if self.state=='work' else None

    @property
    def emote(self):
        # Only existing cosmetic activities. Never interpret production outcomes.
        if self.state=='happy':return 'sparkles'
        if self.state=='stand_idle' and self.node=='coffee':return 'coffee'
        return None

    def _enter(self, state, duration=0):
        self.state=state;self.animation_time=0.0;self.timer=duration

    def go_to(self, destination):
        if self.state=='work' or self.moving:
            raise ValueError('Wait until Abby leaves her workstation before changing destination')
        self.destination=destination
        self.route=self.path(self.node,destination)
        self._enter('walking' if self.route else 'stand_idle')

    def advance(self, seconds):
        seconds=min(0.1 if self.moving else 0.25,max(0.0,seconds))
        self.animation_time+=seconds
        if self.moving:
            before=self.position
            super().advance(seconds)
            dx,dy=self.position[0]-before[0],self.position[1]-before[1]
            if abs(dx)+abs(dy)>0.01:
                self.direction=('east' if dx>0 else 'west') if abs(dx)>abs(dy) else ('south' if dy>0 else 'north')
            if not self.moving:
                if self.node in self.config['workstations']:
                    self.direction='west'
                    self._enter('work',self.rng.uniform(*self.config['work_seconds']))
                else:self._enter('stand_idle',self.pause)
            return
        self.timer=max(0,self.timer-seconds)
        if self.timer>0:return
        if self.state=='work':
            self._enter('happy' if self.rng.random()<0.6 else 'stand_idle',2.4)
        elif self.state=='happy':
            self._enter('stand_idle',self.rng.uniform(1,3))
        elif self.rng.random()<self.config.get('happy_chance',0.2):
            self._enter('happy',2.4)
        else:
            if not self.activities:
                self.activities=list(self.destinations);self.rng.shuffle(self.activities)
                if len(self.activities)>1 and self.activities[-1]==self.node:
                    self.activities[0],self.activities[-1]=self.activities[-1],self.activities[0]
            self.go_to(self.activities.pop())


class AnimatedSprite:
    """Existing cached sprite projection with directional three-frame cycles."""

    def __init__(self, root, config, reference_size):
        self.config=config;self.reference_size=reference_size
        path=Path(root)/config['animations']
        self.manifest=json.loads(path.read_text(encoding='utf-8'))
        self.frames={}
        for state,info in self.manifest['states'].items():
            self.frames[state]=[]
            for name in info['frames']:
                with Image.open(path.parent/name) as image:self.frames[state].append(image.convert('RGBA'))
        self.cache={};self.cached_viewport=None

    def frame_index(self, state, seconds):
        return int(seconds*self.manifest['states'][state]['fps'])%len(self.frames[state])

    def project(self, source_size, viewport, position, bob=0, *,
                state='idle_south', seconds=0, walk_phase=None):
        fit=fit_image(source_size,viewport);rx,ry=self.reference_size
        info=dict(self.manifest,**self.manifest['states'][state])
        unit=self.config['height']/info['standing_height']*min(fit.width/rx,fit.height/ry)
        cw,ch=info['canvas_size'];ax,ay=info['anchor']
        size=max(1,round(cw*unit)),max(1,round(ch*unit))
        if viewport!=self.cached_viewport:
            self.cache.clear();self.cached_viewport=viewport
        index=self.frame_index(state,seconds)
        if state.startswith('walk_') and walk_phase is not None:
            index=int(walk_phase*len(self.frames[state]))%len(self.frames[state])
        key=state,index,size
        if key not in self.cache:
            self.cache[key]=self.frames[state][index].resize(size,Image.Resampling.NEAREST)
        feet=fit.x+position[0]*fit.width/rx,fit.y+(position[1]+bob)*fit.height/ry
        # All movement anchors are centered; state-local geometry preserves old happy art.
        return self.cache[key],(feet[0]+(cw/2-ax)*size[0]/cw,feet[1]+(ch-ay)*size[1]/ch)


class EmoteSprite:
    """Shared visual atlas only; selection belongs to the existing Employee states."""

    def __init__(self, root, manifest, reference_size):
        path=Path(root)/manifest;self.reference_size=reference_size
        self.manifest=json.loads(path.read_text(encoding='utf-8'))
        with Image.open(path.parent/self.manifest['sheet']) as image:self.sheet=image.convert('RGBA')
        self.cache={};self.cached_viewport=None

    def project(self, source_size, viewport, position, body_height, name):
        fit=fit_image(source_size,viewport);rx,ry=self.reference_size
        scale=min(fit.width/rx,fit.height/ry)
        if viewport!=self.cached_viewport:self.cache.clear();self.cached_viewport=viewport
        if name not in self.cache:
            frame=self.sheet.crop(self.manifest['icons'][name])
            height=max(1,round(self.manifest['height']*scale))
            self.cache[name]=frame.resize((max(1,round(frame.width*height/frame.height)),height),Image.Resampling.NEAREST)
        return self.cache[name],(fit.x+position[0]*fit.width/rx,
            fit.y+position[1]*fit.height/ry-(body_height+self.manifest['gap'])*scale)


