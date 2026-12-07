"""Mouse and keyboard screens for the race weekend."""
from direct.gui.DirectGui import DirectButton, DGG
from direct.gui.OnscreenText import OnscreenText
from panda3d.core import TextNode


class RaceMenu:
    def __init__(self, app):
        self.app = app
        self.root = app.aspect2d.attach_new_node('navigation')
        self.root.set_bin('fixed', 25)
        self.buttons = []
        self.actions = []
        self.focus = 0
        self.screen = None
        self.signature = None
        self.return_to = 'menu'
        self.pending = ''
        self.resume_time = 0.
        self.preview = False

    def goto(self, screen):
        self.app.state = screen
        if screen in ('menu', 'modes'):
            self.app.stop_camera()
            self.app.paused = False
        self.app.configure_views()
        self.refresh()

    def ask(self, action):
        self.return_to = self.app.state
        self.pending = action
        self.goto('confirm_exit')

    def accept_action(self):
        a = self.app
        if self.pending == 'quit':
            a.userExit()
        elif self.pending == 'finish_practice':
            self.goto('results')
        elif self.pending == 'restart':
            a.restart_race()
        else:
            self.goto('modes')

    def resume(self):
        self.resume_time = 2.
        self.goto('resume')

    def back(self):
        s = self.app.state
        if s == 'race':
            self.app.pause()
        elif s == 'paused':
            self.resume()
        elif s in ('settings', 'confirm_exit'):
            self.goto(self.return_to)
        elif s == 'replay':
            self.app.toggle_replay()
        elif s == 'devices':
            self.goto('controls')
        elif s in ('results', 'controls'):
            self.goto('modes')
        elif s == 'menu':
            self.ask('quit')
        elif s == 'resume':
            self.goto('paused')
        else:
            self.goto('menu')

    def move(self, direction):
        if self.actions:
            self.focus = (self.focus + direction) % len(self.actions)
            self.paint()

    def activate(self):
        if self.actions:
            self.actions[self.focus]()

    def paint(self):
        for i, button in enumerate(self.buttons):
            base = (.12, .37, .35, 1) if i == self.focus else (.12, .16, .20, 1)
            button['frameColor'] = (base, (.10,.29,.28,1), (.18,.34,.36,1), base)

    def refresh(self):
        a = self.app
        s = a.state
        if self.screen != s:
            self.focus = 0
            self.screen = s
        entries = []
        def add(label, fn, x, z, w=.75, h=.13):
            entries.append((label, fn, x, z, w, h))
        def stack(items):
            for i,(label,fn) in enumerate(items):
                add(label, fn, -.78, .30-i*.17, 1.56)
        if s == 'menu':
            for i,(label,fn) in enumerate((('Chơi',lambda:self.goto('modes')),('Gara',lambda:self.goto('garage')),('Cài đặt',a.open_settings),
                                           ('Hướng dẫn',lambda:self.goto('guide')),('Thoát game',lambda:self.ask('quit')))):
                add(label,fn,-.78,.14-i*.162,.94,.125)
        elif s == 'garage':
            add('Màu sơn   ·   '+a.paint_name, a.next_paint, -.78,.15,.94)
            add('Xoay xe', a.showroom.rotate, -.78,-.025,.94)
            add('Trang chủ', self.back, -.78,-.24,.94)
        elif s == 'modes':
            for i,(key,title) in enumerate((('practice','Luyện tập'),('time','Đua tính giờ'),
                                             ('gp','Grand Prix'),('duel','Hai người'))):
                add(title, lambda k=key:a.pick_mode(k,False,False), -.78+(i%2)*.81,.28-(i//2)*.22,.75,.18)
            add('Xem trình diễn', lambda:a.start_demo(), -.78,-.25)
            add('Trang chủ', self.back,.03,-.25)
        elif s == 'controls':
            settings = a.settings
            mode = a.mode_key
            if mode != 'practice':
                add(f"Số vòng   ‹  {settings['laps']}  ›", lambda:a.cycle_option('laps'),-.8,.23)
            else:
                label = a.race.trial.corner.label if a.race.trial else 'Chạy tự do'
                add(label+'   ›', a.next_practice_corner, -.8,.23)
            if mode in ('gp','mixed'):
                names = {'easy':'Dễ','normal':'Chuẩn','hard':'Khó'}
                add('Đối thủ   ·   '+names[settings['difficulty']], lambda:a.cycle_option('difficulty'),-.8,.06)
            if mode in ('mixed','duel'):
                add('Thêm AI   ·   '+('Bật' if mode=='mixed' else 'Tắt'),
                    lambda:a.pick_mode('duel' if mode=='mixed' else 'mixed',False,False),-.8,-.11)
            easy = settings['driving']=='beginner'
            add('Dễ lái   ·   '+('Bật' if easy else 'Tắt'),a.toggle_beginner,-.8,-.30)
            for i,(key,label) in enumerate((('keyboard','Bàn phím'),('hands','Webcam'))):
                add(('●   ' if settings['input']==key else '')+label,lambda k=key:a.select_input(k),.03,.23-i*.16)
            if settings['input']=='hands':
                add(a.device_name()+'  ›', lambda:self.goto('devices'),.03,-.10)
                add('Kiểm tra lại',a.retry_camera,.03,-.26)
            add('Quay lại', self.back,-.8,-.57)
            if settings['input']=='keyboard' or a.hands_ready():
                add('Bắt đầu',a.begin_race,.03,-.57)
        elif s == 'devices':
            for i,name in enumerate(a.camera_names):
                add(name,lambda k=i:a.choose_camera(k),-.78,.30-i*.16,1.56)
            add('Quay lại',self.back,-.78,-.49)
        elif s == 'paused':
            practice = a.mode_key == 'practice'
            leave = ('Kết thúc buổi tập',lambda:self.ask('finish_practice')) if practice else ('Rời cuộc đua',lambda:self.ask('leave'))
            stack([('Tiếp tục', self.resume),('Chơi lại',lambda:self.ask('restart')),
                   ('Cài đặt',a.open_settings),leave,
                   ('Thoát game',lambda:self.ask('quit'))])
        elif s == 'settings':
            keys=['volume','fullscreen','detail','assists']
            labels=['Âm lượng','Toàn màn hình','HUD chi tiết','Vạch hỗ trợ']
            for i,(key,label) in enumerate(zip(keys,labels)):
                value=a.settings[key]
                display=f'{value*10}%' if key=='volume' else ('Bật' if value else 'Tắt')
                add(label+'   ·   '+display,lambda k=key:a.cycle_option(k),-.78,.30-i*.17,1.56)
            add('Quay lại',self.back,-.78,-.46)
        elif s == 'guide':
            add('Quay lại',self.back,-.78,-.55)
        elif s == 'confirm_exit':
            add('Ở lại',self.back,-.78,-.15)
            add({'finish_practice':'Kết thúc','quit':'Thoát game','leave':'Rời cuộc đua','restart':'Chơi lại'}[self.pending],
                self.accept_action,.03,-.15)
        elif s == 'race':
            # Split screen: the top centre belongs to the two leaderboards, so drop the buttons just below them.
            row = .74 if a.race.mode.players == 2 else .98
            add('Tạm dừng',a.pause,-.16,row,.32,.082)
            if a.hands:
                add('Webcam',self.toggle_preview,.18,row,.27,.082)
        elif s == 'results':
            onward = ('Cua kế tiếp', a.race_next_corner) if a.race.trial else ('Trang chủ',lambda:self.goto('menu'))
            for i,(label,fn) in enumerate((('Đua lại',a.restart_race),('Đổi chế độ',lambda:self.goto('modes')),
                                          onward,('Xem lại',a.toggle_replay))):
                if label == 'Xem lại' and not a.race_recorder.times:
                    continue
                add(label,fn,-.84+i*.425,-.63,.405,.095)
        elif s == 'replay':
            add('Kết quả',a.toggle_replay,-.16,.98,.32,.082)
            for i,(label,fn) in enumerate((('Phát / dừng',a.confirm),
                                           ('−5 s',lambda:a.replay.seek(-5)),
                                           ('+5 s',lambda:a.replay.seek(5)),
                                           ('Đổi xe',a.next_focus),('Góc nhìn',a.toggle_view))):
                add(label,fn,-.80+i*.32,-.65,.30,.09)
        signature=(s,tuple((t,x,z,w,h) for t,_,x,z,w,h in entries))
        if signature == self.signature:
            return
        self.signature=signature
        for button in self.buttons:
            button.destroy()
        self.buttons.clear()
        self.actions=[e[1] for e in entries]
        self.focus=min(self.focus,max(0,len(entries)-1))
        for label,fn,x,z,w,h in entries:
            button=DirectButton(parent=self.root, text=label, text_font=a.font,
                text_scale=min(.044,h*.37), text_align=TextNode.A_center,
                text_pos=(w/2,-h*.63), text_fg=(.94,.97,.98,1), relief=DGG.FLAT,
                frameSize=(0,w,-h,0), pos=(x,0,z), command=fn)
            captions = {'Luyện tập':'Chạy tự do · Săn huy chương', 'Đua tính giờ':'Săn kỷ lục vòng',
                        'Grand Prix':'Đua với 5 đối thủ', 'Hai người':'Chia đôi màn hình'}
            if s == 'modes' and label in captions:
                button['text_pos'] = (w/2,-.075)
                OnscreenText(parent=button, text=captions[label], pos=(w/2,-.133),
                             scale=.031, fg=(.76,.82,.84,1), font=a.font_body)
            self.buttons.append(button)
        self.paint()

    def toggle_preview(self):
        self.preview = not self.preview
