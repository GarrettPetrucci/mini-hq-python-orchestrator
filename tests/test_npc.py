"""Approved visual migration: isolated geometry, cosmetic behavior and real Tk tests."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import hashlib,json,math,random,tkinter as tk,unittest
from unittest.mock import Mock,patch
from PIL import Image,ImageChops
from mini_hq.config import ROOT,load_config,load_operations
from mini_hq.npc import Employee,AnimatedSprite,EmoteSprite
from mini_hq.scene import RoomRenderer,fit_image,hotspot_hit
from mini_hq.gui import Application

PREVIEW_MODEL=dict(header='MINI HQ',line='Isolated visual preview',footer='Click: Activity Center',kind='idle',animate=False)

def isolated_application(root,app=None):
    app,workflows=(load_config() if app is None else (app,load_config()[1]))
    app=deepcopy(app);app['display_period_mode']='manual'
    store=Mock();controller=Mock();controller.operations={o['id']:o for o in load_operations()};controller.shutdown.return_value=True
    reader=Mock();reader.poll.return_value=None;reader.request.return_value=False
    with patch('mini_hq.gui.PresentationReader',return_value=reader):
        ui=Application(root,app,workflows,controller,store)
    ui.presentation=dict(attention=[],active=[],recent_successes=[])
    return ui,store,controller

class NpcTests(unittest.TestCase):
    def setUp(self):
        self.app,_=load_config();self.config=self.app['small_abby'];self.size=tuple(self.app['reference_size'])

    def sprite(self):return AnimatedSprite(ROOT,self.config,self.app['reference_size'])

    def test_archive_records_all_original_references_and_exact_original_bytes(self):
        archive=ROOT/'assets/archive/2026-11-03_visual_migration'
        refs=json.loads((archive/'references_before.json').read_text(encoding='utf-8'))
        self.assertTrue(refs['replacement_images_loaded']);self.assertEqual(len(refs['original_assets']),21)
        for name,expected in refs['original_assets'].items():
            self.assertEqual(hashlib.sha256((archive/name).read_bytes()).hexdigest(),expected)
        for i in range(1,4):
            name=f'assets/avatars/small_abby/extracted/happy_{i:02d}.png'
            self.assertFalse((ROOT/name).exists());self.assertTrue((archive/name).is_file())

    def test_all_sixteen_installed_movement_frames_are_exact_approved_copies(self):
        ledger=json.loads((ROOT/'assets/archive/2026-11-03_visual_migration/references_before.json').read_text(encoding='utf-8'))['replacement_assets']
        sources={Path(name).name:value for name,value in ledger.items() if '/frames/' in name}
        self.assertEqual(len(sources),16)
        for name,expected in sources.items():
            target=ROOT/'assets/avatars/small_abby/extracted'/name
            self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(),expected)
            with Image.open(target) as im:
                self.assertEqual(im.size,(160,160));self.assertEqual(im.mode,'RGBA')
                self.assertEqual(im.getchannel('A').getbbox()[3],153)
        archive=ROOT/'assets/archive/2026-11-04_modular_office'
        receipt=json.loads((archive/'archive_verification.json').read_text(encoding='utf-8'))
        self.assertEqual(hashlib.sha256((archive/'room_blank.png').read_bytes()).hexdigest(),ledger['assets/test/blank_room.png'])
        self.assertEqual(receipt['original_sha256'],ledger['assets/test/blank_room.png'])
        self.assertEqual(self.app['background'],'assets/room_blank_v1.png')
        self.assertEqual(hashlib.sha256((ROOT/'assets/empty_room_blank.png').read_bytes()).hexdigest(),'7f252632bf7201d9459c94f60bf067a3ec319c7541814c54114511c6fbc733c8')

    def test_manifest_loads_all_states_using_new_style_only_without_seated_references(self):
        sprite=self.sprite()
        self.assertEqual(set(sprite.frames),{'happy'}|{f'{kind}_{d}' for kind in ('idle','walk') for d in ('north','south','east','west')})
        self.assertEqual(len(sprite.frames['happy']),1)
        self.assertEqual(sprite.manifest['states']['happy']['frames'],['idle_south.png'])
        self.assertEqual(sprite.manifest['anchor'],[80,153])
        for d in ('north','south','east','west'):
            self.assertEqual(len(sprite.frames['walk_'+d]),3);self.assertEqual(len(sprite.frames['idle_'+d]),1)

    def test_four_direction_three_frame_cadence_and_feet_are_stable_at_both_sizes(self):
        sprite=self.sprite()
        for viewport in ((600,350),(1200,700)):
            for direction in ('north','south','east','west'):
                frames=[];anchors=[]
                for phase in (0,1/3,2/3):
                    image,anchor=sprite.project(self.size,viewport,(1200,455),state='walk_'+direction,walk_phase=phase)
                    frames.append(image.tobytes());anchors.append(anchor)
                self.assertEqual(len(set(frames)),3);self.assertEqual(len(set(anchors)),1)
                self.assertEqual(sprite.frame_index('walk_'+direction,3/7),0)

    def test_all_routes_keep_feet_and_shoes_out_of_desks_counters_and_walls(self):
        # Physical desk bodies exclude the PNG's very faint transparent glow.
        boxes=[(1078+258*col,335+142*row,1148+258*col,464+142*row)
               for col in range(2) for row in range(3)]
        boxes += [(675,200,740,323),(940,200,1005,323),(1540,200,1595,309)]
        npc=Employee(self.config,random.Random(7))
        for first,second in self.config['edges']:
            a,b=npc.points[first],npc.points[second]
            for step in range(101):
                x,y=(a[i]+(b[i]-a[i])*step/100 for i in (0,1))
                self.assertTrue(95<=x<=1550 and 350<=y<=765)
                for left,top,right,bottom in boxes:
                    self.assertFalse(left-12<x<right+12 and top-3<y<bottom+3,(first,second,x,y))
        for destination in self.config['workstations']:self.assertTrue(npc.path(npc.node,destination))

    def test_all_six_workstations_use_west_idle_on_anchor_then_resume_walking(self):
        directions=set()
        for name,station in self.config['workstations'].items():
            npc=Employee(self.config,random.Random(3));npc.go_to(name);states=set()
            for _ in range(3500):
                before=npc.position;npc.advance(.1);states.add(npc.state);directions.add(npc.direction)
                self.assertLessEqual(math.dist(before,npc.position),7.001)
                if npc.state=='work':break
            self.assertEqual(npc.workstation,name);self.assertEqual(npc.position,tuple(station['anchor']))
            self.assertEqual(npc.animation_state,'idle_west');self.assertNotIn('sitting_down',states)
            anchor=npc.position;npc.advance(.1);self.assertEqual(npc.position,anchor)
            for _ in range(1500):
                npc.advance(.1)
                if npc.moving:break
            self.assertTrue(npc.moving);self.assertIsNone(npc.workstation)
            npc.advance(.1);directions.add(npc.direction)
        self.assertTrue({'north','south','east','west'}<=directions)

    def test_assigned_workstation_reuses_existing_destination_loop(self):
        for name in self.config['workstations']:
            config=deepcopy(self.config);config['assigned_workstation']=name
            npc=Employee(config,random.Random(2))
            self.assertEqual(set(npc.destinations),{name,'coffee','tv','postit'})

    def test_cosmetic_happy_and_coffee_emotes_do_not_interpret_job_outcomes(self):
        npc=Employee(self.config);self.assertIsNone(npc.emote)
        npc.state='happy';self.assertEqual(npc.emote,'sparkles')
        npc.state='stand_idle';npc.node='coffee';self.assertEqual(npc.emote,'coffee')
        npc.node='desk_1';npc.state='work';self.assertIsNone(npc.emote)
        self.assertFalse(hasattr(npc,'controller'))

    def test_emote_atlas_is_reusable_and_tracks_head_when_position_or_scale_changes(self):
        emotes=EmoteSprite(ROOT,self.config['emotes'],self.size)
        self.assertEqual(len(emotes.manifest['icons']),15)
        for viewport in ((600,350),(1200,700)):
            fit=fit_image(self.size,viewport)
            for name in emotes.manifest['icons']:
                image,at=emotes.project(self.size,viewport,(1200,455),self.config['height'],name)
                self.assertEqual(image.mode,'RGBA');self.assertTrue(image.getchannel('A').getbbox())
                same,other=emotes.project(self.size,viewport,(1245,584),self.config['height'],name)
                self.assertIs(image,same);self.assertNotEqual(at,other)
                self.assertLess(at[1],fit.y+(455-self.config['height'])*fit.height/self.size[1])

    def test_room_scales_and_all_six_cushions_have_consistent_visible_width(self):
        room=RoomRenderer(ROOT,self.app);self.assertEqual(room.original.size,(1670,941));self.assertEqual(len(room.objects),18)
        for viewport in ((600,350),(1200,700)):
            image=room.render(viewport,PREVIEW_MODEL,period=dict(season=2026,week=9))
            self.assertEqual(image.size,viewport)
        self.assertTrue(all(e['box'][2]-e['box'][0]==64 for e,_ in room.objects if '/cushions/' in e['image']))
        self.assertTrue(all(im.getchannel('A').getextrema()[0]==0 for _,im in room.objects))

    def test_all_six_laptops_are_static_and_independent_of_workstation_occupancy(self):
        room=RoomRenderer(ROOT,self.app)
        no_laptops=deepcopy(self.app);no_laptops['small_abby']['workstations']={}
        base=RoomRenderer(ROOT,no_laptops).render(self.size,PREVIEW_MODEL)
        image=room.render(self.size,PREVIEW_MODEL)
        ledger=json.loads((ROOT/'assets/archive/2026-11-03_visual_migration/references_before.json').read_text(encoding='utf-8'))['replacement_assets']
        self.assertEqual(hashlib.sha256((ROOT/'assets/scene/laptop.png').read_bytes()).hexdigest(),ledger['assets/test/laptop.png'])
        for name,(entry,prop) in room.laptops.items():
            expected=entry['box']
            self.assertIsNotNone(ImageChops.difference(base.crop(expected),image.crop(expected)).getbbox())
            self.assertIn(expected[2]-expected[0],(23,24))
            self.assertEqual(image.tobytes(),room.render(self.size,PREVIEW_MODEL,workstation=name).tobytes())

    def test_115_scale_preserves_true_feet_and_lifts_emotes_without_scaling_icons(self):
        self.assertEqual(self.config['height'],92)
        original=deepcopy(self.config);original['height']=80
        sprites=[AnimatedSprite(ROOT,c,self.size) for c in (original,self.config)]
        emotes=EmoteSprite(ROOT,self.config['emotes'],self.size)
        for viewport in ((600,350),(1200,700),self.size):
            fit=fit_image(self.size,viewport);scale=min(fit.width/self.size[0],fit.height/self.size[1])
            for direction in ('north','south','east','west'):
                for phase in (0,1/3,2/3):
                    samples=[s.project(self.size,viewport,(1190,435),state='walk_'+direction,walk_phase=phase) for s in sprites]
                    self.assertAlmostEqual(samples[1][0].height/samples[0][0].height,1.15,delta=.04)
                    true_feet=[anchor[1]-7*frame.height/160 for frame,anchor in samples]
                    self.assertAlmostEqual(true_feet[0],true_feet[1])
            a,old=emotes.project(self.size,viewport,(1190,435),80,'sparkles')
            b,new=emotes.project(self.size,viewport,(1190,435),92,'sparkles')
            self.assertIs(a,b);self.assertAlmostEqual(old[1]-new[1],12*scale)

    def test_visible_cushions_and_work_poses_align_consistently_next_to_all_six_desks(self):
        colors=[];sprite=self.sprite()
        for i,(name,station) in enumerate(self.config['workstations'].items()):
            x,y=station['anchor'];column=i//3;row=i%3
            self.assertEqual((x,y),(1186+258*column,425+142*row))
            self.assertEqual(self.config['waypoints'][name],[x,y])
            entry=RoomRenderer(ROOT,self.app).cushions[name][0];box=entry['box']
            self.assertEqual((box[0]+box[2])/2,x);self.assertLessEqual(abs((box[1]+box[3])/2-y),.5)
            colors.append(Path(entry['image']).stem.split('_')[0])
            crop=entry['crop'];self.assertLessEqual(abs((box[3]-box[1])-64*(crop[3]-crop[1])/(crop[2]-crop[0])),.5)
            desk=RoomRenderer(ROOT,self.app).desks[name][0]['box']
            self.assertEqual(box[0]-desk[2],6)
            self.assertTrue(station['origin'][1]+65<=y<=station['origin'][1]+95)
            frame,at=sprite.project(self.size,self.size,(x,y),state='idle_west')
            # Transparent sprite margins are not collision geometry. Inspect actual
            # opaque pixels, including all approach/departure walking frames.
            room=RoomRenderer(ROOT,self.app)
            desk_mask=Image.new('L',self.size)
            for entry,prop in room.desks.values():
                l,t,r,b=entry['box']
                mask=prop.resize((r-l,b-t),Image.Resampling.NEAREST).getchannel('A').point(lambda a:255 if a>=128 else 0)
                desk_mask.paste(mask,(l,t))
            approach=self.config['waypoints'][name+'_approach']
            self.assertEqual(approach[1],y)
            for state in ('idle_west','walk_west','walk_east'):
                for phase in (0,1/3,2/3):
                    for step in range(16):
                        position=(x+(approach[0]-x)*step/15,y)
                        frame,at=sprite.project(self.size,self.size,position,state=state,walk_phase=phase)
                        body=Image.new('L',self.size)
                        body.paste(frame.getchannel('A').point(lambda a:255 if a>=128 else 0),
                                   (round(at[0]-frame.width/2),round(at[1]-frame.height)))
                        self.assertIsNone(ImageChops.multiply(body,desk_mask).getbbox(),(name,state,phase,position))
        self.assertEqual(colors,['red','white','green','red','white','green'])

    def test_laptops_are_entirely_inside_desktop_and_clear_plants_binders_and_edges(self):
        room=RoomRenderer(ROOT,self.app)
        # Render the actual desks, then inspect the underlying pixels before laptop
        # compositing. Independently measured source-art rectangles cover the
        # clear central mat surface, excluding all plants, stationery and books.
        mats=[(449,760,686,1130),(446,760,680,1120),(447,800,711,1170),
              (448,780,699,1140),(445,780,687,1140),(565,680,768,980)]
        office=room.original.copy()
        for entry,prop in room.desks.values():room._paste_prop(office,entry,prop)
        for i,(name,station) in enumerate(self.config['workstations'].items()):
            box,prop=room.laptops[name]
            left,top,right,bottom=box['box']
            width,height=(23,18) if i in (0,1,5) else (24,19)
            self.assertEqual((right-left,bottom-top),(width,height))
            self.assertLessEqual(abs(height-width*prop.height/prop.width),.5)
            desk=room.desks[name][0];dl,dt,dr,db=desk['box'];cl,ct,cr,cb=desk['crop']
            image=prop.resize((width,height),Image.Resampling.NEAREST)
            for sy in range(height):
                for sx in range(width):
                    if image.getpixel((sx,sy))[3]<8:continue
                    source_x=cl+(left+sx+.5-dl)*(cr-cl)/(dr-dl)
                    source_y=ct+(top+sy+.5-dt)*(cb-ct)/(db-dt)
                    ml,mt,mr,mb=mats[i]
                    self.assertTrue(ml<source_x<mr and mt<source_y<mb,(name,sx,sy,source_x,source_y))
                    r,g,b=office.getpixel((left+sx,top+sy))
                    color_matches=(r>g>b,max(r,g,b)-min(r,g,b)<60,r>g and b>g,
                                   r>g*1.5 and r>b,b>r and b>g,g>r and g>b)
                    self.assertTrue(color_matches[i],(name,sx,sy,(r,g,b)))

    def test_six_independent_desks_use_assigned_exact_art_and_proportional_visible_bounds(self):
        room=RoomRenderer(ROOT,self.app)
        self.assertEqual(len(room.desks),6);self.assertEqual(len(room.cushions),6);self.assertEqual(len(room.laptops),6)
        hashes=['41e336ca62cf6961cdef1b82dbb9e89021254c1a1a04c08387bc7a91677daec3',
                '6017d453ad245d79364e78e9abf15c2255614dcdce33e23e598e93e06b432781',
                '44eb80a3fe5a849ef65ef0ccdec385c2df1b208e9ece3cbee5f19dc5e9946278',
                'fe8561a99fe408611cec1e8c62705224bd02851efcbec522c390c66da76afae7',
                'c09cdb63e74b251fa3dc36cddb3d5d835c73367e472d25ee5e83bda67c8e6f54',
                '4c81acee4debd2fc54abf55a1ed2270cdf863c4ed14084356d5be35a9db23832']
        self.assertEqual(len({tuple(e['box']) for e,_ in room.desks.values()}),6)
        self.assertEqual(len({im.tobytes() for _,im in room.desks.values()}),6)
        without=deepcopy(self.app);without['small_abby']['workstations']={}
        plain=RoomRenderer(ROOT,without).render(self.size,PREVIEW_MODEL)
        furnished=room.render(self.size,PREVIEW_MODEL)
        for i,(name,(entry,prop)) in enumerate(room.desks.items(),1):
            self.assertEqual(entry['image'],f'assets/desk_{i}.png')
            source=ROOT/entry['image'];self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),hashes[i-1])
            with Image.open(source) as image:
                visible=image.getchannel('A').point(lambda v:255 if v>8 else 0).getbbox()
                self.assertEqual(tuple(entry['crop']),visible)
                self.assertEqual(prop.tobytes(),image.crop(visible).tobytes())
            l,t,r,b=entry['box'];self.assertEqual(b-t,129)
            self.assertLessEqual(abs((r-l)-129*prop.width/prop.height),.5)
            self.assertEqual(r,1148+258*((i-1)//3))
            self.assertIsNotNone(ImageChops.difference(plain.crop(entry['box']),furnished.crop(entry['box'])).getbbox())
        # Rendering creates no furniture in the preserved empty background file.
        self.assertEqual(hashlib.sha256((ROOT/self.app['background']).read_bytes()).hexdigest(),'fd5d5b0f110f28675f90501763a29632ad85e673df07efb6d523bc3c6c9d74af')

    def test_cozy_room_archive_native_aspect_and_artwork_hotspots(self):
        archive=ROOT/'assets/archive/2026-11-04_cozy_office_v1'
        receipt=json.loads((archive/'archive_verification.json').read_text())
        expected='7f252632bf7201d9459c94f60bf067a3ec319c7541814c54114511c6fbc733c8'
        self.assertEqual(receipt['original_sha256'],expected)
        self.assertEqual(receipt['archive_sha256'],expected)
        self.assertEqual(hashlib.sha256((archive/'empty_room_blank.png').read_bytes()).hexdigest(),expected)
        self.assertEqual(self.size,(1670,941))
        self.assertEqual(self.app['tv_screen'],[966,78,1235,213])
        self.assertEqual(self.app['postit_board'],[1276,79,1538,220])
        self.assertEqual(self.app['period_nameplate'],[987,250,1217,283])
        room=RoomRenderer(ROOT,self.app)
        for viewport in ((600,315),(1200,665)):
            fit=fit_image(room.original.size,viewport)
            scale=min(viewport[0]/1670,viewport[1]/941)
            self.assertLessEqual(abs(fit.width-1670*scale),.5)
            self.assertLessEqual(abs(fit.height-941*scale),.5)
            image=room.render(viewport,PREVIEW_MODEL)
            self.assertEqual(image.size,viewport)
            # Open left floor remains the exact nearest-neighbor background,
            # with no independently added furniture or duplicate decorations.
            floor=(round(100*fit.scale_x),round(350*fit.scale_y),round(900*fit.scale_x),round(700*fit.scale_y))
            source=room.original.resize((fit.width,fit.height),Image.Resampling.NEAREST)
            actual=image.crop((fit.x+floor[0],fit.y+floor[1],fit.x+floor[2],fit.y+floor[3]))
            self.assertIsNone(ImageChops.difference(source.crop(floor),actual).getbbox())

    def test_every_active_body_frame_is_one_of_the_approved_new_style_frames(self):
        sprite=self.sprite();base=ROOT/'assets/avatars/small_abby/extracted'
        ledger=json.loads((ROOT/'assets/archive/2026-11-03_visual_migration/references_before.json').read_text(encoding='utf-8'))['replacement_assets']
        approved={value for name,value in ledger.items() if '/frames/' in name}
        for state,info in sprite.manifest['states'].items():
            for name in info['frames']:
                path=(base/name).resolve();self.assertEqual(path.parent,base)
                self.assertIn(hashlib.sha256(path.read_bytes()).hexdigest(),approved)
            self.assertTrue(all(frame.size==(160,160) for frame in sprite.frames[state]))
        npc=Employee(self.config,random.Random(7))
        for _ in range(5000):
            npc.advance(.1);self.assertIn(npc.animation_state,sprite.frames)

    def test_canonical_assets_previews_and_runtime_paths_are_new_style_and_staging_free(self):
        base=ROOT/'assets/avatars/small_abby';extracted=base/'extracted'
        self.assertEqual(self.config['animations'],'assets/avatars/small_abby/extracted/animations.json')
        self.assertEqual(self.config['image'],'assets/avatars/small_abby/extracted/idle_south.png')
        self.assertFalse((ROOT/'assets/test').exists());self.assertFalse((base/'movement').exists())
        self.assertEqual(len(list(extracted.glob('*.png'))),16)
        self.assertFalse(any(p.name.startswith(('happy_','sit_','stand_idle_','walk_4frame_')) for p in extracted.iterdir()))
        self.assertEqual(Image.open(base/'small_abby_template.png').size,(640,800))
        reference=Image.open(base/'small_abby_directional_reference.png').convert('RGBA')
        for i,d in enumerate(('south','north','east','west')):
            frame=Image.open(extracted/f'idle_{d}.png').convert('RGBA')
            self.assertEqual(reference.crop((i*160,0,(i+1)*160,160)).tobytes(),frame.tobytes())
            with Image.open(base/'previews'/f'walk_{d}.gif') as gif:self.assertEqual(gif.n_frames,3)
        self.assertEqual({p.suffix for p in (base/'previews').iterdir()},{'.png','.gif','.md'})
        for folder in ('mini_hq','config'):
            for path in (ROOT/folder).rglob('*'):
                if path.suffix in ('.py','.json'):
                    self.assertNotIn('assets/test',path.read_text(encoding='utf-8'))

    def test_visual_height_does_not_change_actual_walking_speed_or_cadence(self):
        original=deepcopy(self.config);original['height']=80
        a=Employee(original,random.Random(9));b=Employee(self.config,random.Random(9))
        for npc in (a,b):npc.go_to('coffee')
        for _ in range(600):
            a.advance(.1);b.advance(.1)
            self.assertEqual(a.position,b.position);self.assertEqual(a.walk_phase,b.walk_phase)
            self.assertEqual(a.animation_time,b.animation_time);self.assertEqual(a.animation_state,b.animation_state)

    def test_enlarged_happy_emote_clears_period_panel_while_remaining_above_head(self):
        emotes=EmoteSprite(ROOT,self.config['emotes'],self.size)
        position=self.config['workstations']['desk_1']['anchor']
        for viewport in ((600,315),(1200,665),self.size):
            fit=fit_image(self.size,viewport)
            image,at=emotes.project(self.size,viewport,position,self.config['height'],'sparkles')
            panel_bottom=fit.y+self.app['period_nameplate'][3]*fit.height/self.size[1]
            self.assertGreaterEqual(at[1]-image.height,panel_bottom-.5)
            self.assertLess(at[1],fit.y+(position[1]-self.config['height'])*fit.height/self.size[1])

    def test_tv_attention_and_board_callbacks_are_unchanged_at_both_sizes(self):
        ui=Application.__new__(Application);ui.app=self.app;ui.renderer=SimpleNamespace(original=Image.new('RGB',self.size));ui.canvas=Mock()
        ui.open_activity=Mock();ui.open_operations_board=Mock()
        for viewport in ((600,350),(1200,700)):
            ui.canvas.winfo_width.return_value=viewport[0];ui.canvas.winfo_height.return_value=viewport[1];fit=fit_image(self.size,viewport)
            def event(key):
                box=self.app[key];return SimpleNamespace(x=fit.x+(box[0]+box[2])/2*fit.width/self.size[0],y=fit.y+(box[1]+box[3])/2*fit.height/self.size[1])
            ui.current_tv_model=dict(primary_run_id=25,attention=True);ui._room_click(event('tv_screen'))
            ui.open_activity.assert_called_with(run_id=25,attention=False)
            ui.current_tv_model=dict(primary_run_id=None,attention=True);ui._room_click(event('tv_screen'))
            ui.open_activity.assert_called_with(run_id=None,attention=True)
            ui._room_click(event('postit_board'));self.assertTrue(ui.open_operations_board.called)
            self.assertFalse(hotspot_hit(self.app,'tv_screen',self.size,viewport,0,0))

    def test_minimized_tick_does_not_advance_or_touch_controller(self):
        ui=Application.__new__(Application);ui.closing=False;ui.npc=Employee(self.config);ui.npc.go_to('coffee');ui.npc_last_tick=10
        ui.root=Mock();ui.root.state.return_value='iconic';ui.controller=Mock();ui._position_npc=Mock()
        position=ui.npc.position
        with patch('mini_hq.gui.time.monotonic',return_value=100):ui._npc_tick()
        self.assertEqual(ui.npc.position,position);ui._position_npc.assert_not_called();self.assertEqual(ui.controller.mock_calls,[])

    def test_native_canvas_work_laptop_and_emote_layers_without_production_access(self):
        root=tk.Tk();ui,store,controller=isolated_application(root)
        with patch('mini_hq.gui.tv_from_snapshot',return_value=dict(PREVIEW_MODEL)):
            try:
                for width,height in ((600,350),(1200,700)):
                    root.geometry(f'{width}x{height}');root.update();ui.render(force=True)
                    self.assertEqual((root.winfo_width(),root.winfo_height()),(width,height))
                ui.npc.node='desk_1';ui.npc.position=tuple(self.config['workstations']['desk_1']['anchor']);ui.npc.direction='west';ui.npc.state='work';ui.npc.timer=999
                ui.render(force=True);self.assertEqual(ui.npc.animation_state,'idle_west')
                self.assertEqual(root.tk.call('image','width',ui.canvas.itemcget(ui.npc_item,'image')),ui.npc_photo.width())
                ui.npc.state='happy';ui._position_npc();self.assertEqual(ui.canvas.itemcget(ui.emote_item,'state'),'normal')
                visible_top=ui.canvas.coords(ui.npc_item)[1]-ui.npc_photo.height()+ui.npc_photo_source.getchannel('A').getbbox()[1]
                self.assertLess(ui.canvas.coords(ui.emote_item)[1],visible_top)
                self.assertEqual(ui.canvas.find_all()[-1],ui.emote_item)
                controller.submit.assert_not_called();store.execute.assert_not_called();store.event.assert_not_called()
            finally:ui.close()
