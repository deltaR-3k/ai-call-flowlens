import AppKit
import WebKit
import UniformTypeIdentifiers

final class App: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandler, NSWindowDelegate, NSToolbarDelegate {
    let identifiers=["views","freeze","snapshot","about","appearance"].map {NSToolbarItem.Identifier($0)}
    enum Theme: Int, CaseIterable {
        case system, light, dark
        var title: String { ["跟随系统","浅色","深色"][rawValue] }
        var symbol: String { ["circle.lefthalf.filled","sun.max","moon"][rawValue] }
        var appearance: NSAppearance? {
            switch self {
            case .system: return nil
            case .light: return NSAppearance(named: .aqua)
            case .dark: return NSAppearance(named: .darkAqua)
            }
        }
    }
    private let preference = "FlowLensAppearance"
    private var theme = Theme.system
    private var appearanceMenus: [NSMenu] = []
    private var appearanceButton: NSMenuToolbarItem?
    private var observation: NSKeyValueObservation?
    func appearanceMenu() -> NSMenu {
        let menu = NSMenu(title:"外观")
        for mode in Theme.allCases {
            let choice = item(mode.title,#selector(changeAppearance(_:)))
            choice.image = NSImage(systemSymbolName:mode.symbol,accessibilityDescription:nil)
            choice.tag = mode.rawValue
            choice.state = theme == mode ? .on : .off
            menu.addItem(choice)
        }
        appearanceMenus.append(menu)
        return menu
    }
    func updateAppearanceButton() {
        appearanceButton?.image = NSImage(systemSymbolName:theme.symbol,accessibilityDescription:"外观")
        appearanceButton?.toolTip = "外观 · " + theme.title
    }
    @objc func changeAppearance(_ sender: NSMenuItem) {
        guard let next = Theme(rawValue:sender.tag) else {return}
        theme = next
        if !test { UserDefaults.standard.set(theme.rawValue,forKey:preference) }
        for menu in appearanceMenus {
            menu.items.forEach { $0.state = $0.tag == theme.rawValue ? .on : .off }
        }
        updateAppearanceButton()
        NSApp.appearance = theme.appearance
        syncAppearance()
    }
    func syncAppearance() {
        guard ready else {return}
        let dark = NSApp.effectiveAppearance.bestMatch(from:[.darkAqua,.aqua]) == .darkAqua
        page.evaluateJavaScript("applyAppearance(\(dark))")
    }
    // Resolve just the installed apps' artwork once, without launching them.
    func localArtwork() -> String {
        let resources = "/Applications/ChatGPT.app/Contents/Resources/"
        let sources = [resources+"icon-chatgpt.png","/Applications/Claude.app","/Applications/Antigravity.app",resources+"icon-codex-light.png",resources+"icon-codex-dark-color.png"]
        var icons = [String]()
        for path in sources {
            let icon: NSImage?
            if !FileManager.default.fileExists(atPath:path) { icon=nil }
            else if path.hasSuffix(".app") { icon=NSWorkspace.shared.icon(forFile:path) }
            else { icon=NSImage(contentsOfFile:path) }
            guard let image=icon,
                  let bitmap=NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:96,pixelsHigh:96,bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0),
                  let context=NSGraphicsContext(bitmapImageRep:bitmap)
            else { icons.append(""); continue }
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.current=context
            context.imageInterpolation = .high
            image.draw(in:NSRect(x:0,y:0,width:96,height:96))
            NSGraphicsContext.restoreGraphicsState()
            if let png=bitmap.representation(using:.png,properties:[:]){
                icons.append("data:image/png;base64,"+png.base64EncodedString())
            } else {icons.append("")}
        }
        let json = try! JSONSerialization.data(withJSONObject:icons)
        return "window.localArtwork=" + String(decoding:json,as:UTF8.self)
    }
    var picker:NSSegmentedControl!
    var frozen = false
    var freezeButton:NSToolbarItem?
    func toolbarDefaultItemIdentifiers(_ toolbar:NSToolbar)->[NSToolbarItem.Identifier] {
        [.flexibleSpace,identifiers[0],.flexibleSpace,identifiers[4],identifiers[1],identifiers[2],.space,identifiers[3]]
    }
    func toolbarAllowedItemIdentifiers(_ toolbar:NSToolbar)->[NSToolbarItem.Identifier] {
        toolbarDefaultItemIdentifiers(toolbar)
    }
    func toolbar(_ toolbar:NSToolbar,itemForItemIdentifier id:NSToolbarItem.Identifier,willBeInsertedIntoToolbar flag:Bool)->NSToolbarItem? {
        if id == identifiers[4] {
            let button = NSMenuToolbarItem(itemIdentifier:id)
            button.label="外观"
            button.menu=appearanceMenu()
            button.showsIndicator=true
            appearanceButton=button
            updateAppearanceButton()
            return button
        }
        let item=NSToolbarItem(itemIdentifier:id)
        item.target=self
        if id==identifiers[0] {
            let labels=["总览","调用","连接","小时"]
            picker=NSSegmentedControl(labels:labels,trackingMode:.selectOne,target:self,action:#selector(switchView))
            picker.selectedSegment=0
            picker.segmentStyle = .automatic
            let icons=["chart.bar.xaxis","arrow.triangle.branch","network","clock"]
            for i in 0..<4 {
                picker.setImage(NSImage(systemSymbolName:icons[i],accessibilityDescription:nil),forSegment:i)
                picker.setImageScaling(.scaleProportionallyDown,forSegment:i)
                picker.setWidth(82,forSegment:i)
            }
            picker.sizeToFit()
            item.view=picker
            item.label="视图"
            return item
        }
        let metadata:[(String,String,Selector)] = [("暂停画面","pause",#selector(freeze)),("导出快照","square.and.arrow.up",#selector(save)),("统计口径","info.circle",#selector(info))]
        guard let k=identifiers.firstIndex(of:id) else{return nil}
        let (label,symbol,action)=metadata[k-1]
        item.label=label;item.toolTip=label
        item.image=NSImage(systemSymbolName:symbol,accessibilityDescription:label)
        item.action=action
        if k==1 {freezeButton=item}
        return item
    }
    @objc func switchView(){page.evaluateJavaScript("go(\(picker.selectedSegment))")}
    @objc func freeze(){
        if latest==nil{return}
        frozen.toggle()
        let label=frozen ? "恢复画面" : "暂停画面"
        freezeButton?.toolTip=label
        freezeButton?.image=NSImage(systemSymbolName:frozen ? "play.fill":"pause",accessibilityDescription:label)
        page.evaluateJavaScript("freeze(\(frozen))")
    }
    @objc func info(){page.evaluateJavaScript("helpDialog()")}
    var win:NSWindow!
    var page:WKWebView!
    var status:NSStatusItem!
    var ready=false, quitting=false, checked=false
    var proc:Process?
    var latest:[String:Any]?
    var last=Date()
    let test=CommandLine.arguments.contains("--check")
    let root=Bundle.main.resourceURL!
    var fileIndex=0
    func item(_ title:String,_ sel:Selector,_ key:String="")->NSMenuItem {
        let x=NSMenuItem(title:title,action:sel,keyEquivalent:key);x.target=self;return x
    }
    func applicationDidFinishLaunching(_ n:Notification) {
        theme = test ? .dark : (Theme(rawValue:UserDefaults.standard.integer(forKey:preference)) ?? .system)
        NSApp.appearance=theme.appearance
        let main=NSMenu(), app=NSMenu()
        let a=NSMenuItem();main.addItem(a);a.submenu=app
        app.addItem(item("显示流迹",#selector(show)))
        app.addItem(item("导出诊断快照…",#selector(save),"s"))
        app.addItem(item("关闭窗口",#selector(hide),"w"))
        app.addItem(NSMenuItem.separator())
        app.addItem(item("退出流迹",#selector(stop),"q"))
        let edit=NSMenuItem();main.addItem(edit);edit.submenu=NSMenu(title:"编辑")
        edit.submenu?.addItem(withTitle:"复制",action:#selector(NSText.copy(_:)),keyEquivalent:"c")
        edit.submenu?.addItem(withTitle:"全选",action:#selector(NSText.selectAll(_:)),keyEquivalent:"a")
        let appearanceItem=NSMenuItem()
        main.addItem(appearanceItem)
        appearanceItem.submenu=appearanceMenu()
        NSApp.mainMenu=main
        status=NSStatusBar.system.statusItem(withLength:NSStatusItem.variableLength)
        status.button?.image=NSImage(systemSymbolName:"waveform.path.ecg",accessibilityDescription:"流迹")
        status.button?.imagePosition = .imageLeading
        status.button?.title=" AI"
        status.button?.target=self;status.button?.action = #selector(show)
        let screen=NSScreen.main?.visibleFrame.size ?? NSSize(width:1280,height:850)
        win=NSWindow(contentRect:NSRect(x:0,y:0,width:min(1112,screen.width-40),height:min(650,screen.height-64)),styleMask:[.titled,.closable,.miniaturizable,.resizable],backing:.buffered,defer:false)
        win.title="流迹"
        win.minSize=NSSize(width:930,height:640);win.isReleasedWhenClosed=false
        win.delegate=self
        let toolbar=NSToolbar(identifier:"FlowLensUnified")
        toolbar.delegate=self
        toolbar.displayMode = .iconOnly
        win.toolbarStyle = .unified
        win.toolbar=toolbar
        win.titlebarAppearsTransparent=true
        let conf=WKWebViewConfiguration()
        conf.websiteDataStore = .nonPersistent()
        conf.userContentController.add(self,name:"ui")
        conf.userContentController.addUserScript(WKUserScript(source:localArtwork(),injectionTime:.atDocumentStart,forMainFrameOnly:true))
        observation=NSApp.observe(\.effectiveAppearance,options:[.new]) { [weak self] _,_ in
            DispatchQueue.main.async {self?.syncAppearance()}
        }
        page=WKWebView(frame:win.contentView!.bounds,configuration:conf)
        page.navigationDelegate=self
        let backdrop=NSVisualEffectView(frame:win.contentView!.bounds)
        backdrop.blendingMode = .behindWindow
        backdrop.material = .underWindowBackground
        backdrop.state = .followsWindowActiveState
        page.setValue(false,forKey:"drawsBackground")
        page.autoresizingMask=[.width,.height]
        backdrop.addSubview(page)
        win.contentView=backdrop
        win.center()
        if !test {win.setFrameAutosaveName("FlowLensPanel2")}
        page.loadFileURL(root.appendingPathComponent("index.html"),allowingReadAccessTo:root)
        show()
        launch()
        Timer.scheduledTimer(withTimeInterval:5,repeats:true){[weak self] _ in
            guard let self=self else{return}
            if self.quitting {return}
            if self.proc?.isRunning != true || Date().timeIntervalSince(self.last)>12 {
                self.status.button?.title=" —"
                self.send(["fault":"采集进程无响应"])
                if self.proc?.isRunning != true && !self.test {self.launch()}
            }
        }
        if test {print("window",win.windowNumber);fflush(stdout)};if test {DispatchQueue.main.asyncAfter(deadline:.now()+20){self.stop()}}
    }
    func launch(){
        let p=Process(),out=Pipe()
        let py = ProcessInfo.processInfo.environment["FLOWLENS_PYTHON"] ?? "/usr/bin/python3"
        p.executableURL=URL(fileURLWithPath:py)
        p.arguments=["-E","-s","-B","-u",root.appendingPathComponent("monitor.py").path]
        p.currentDirectoryURL=root
        p.standardInput=FileHandle.nullDevice;p.standardOutput=out
        if test {p.arguments?.append("--check")}
        do {try p.run()}catch{send(["fault":"Python 采集器无法启动"]);return}
        proc=p
        DispatchQueue.global(qos:.utility).async {
            var pending=Data()
            while true {
                let data=out.fileHandleForReading.availableData
                if data.isEmpty {break}
                pending.append(data)
                while let i=pending.firstIndex(of:10){
                    let row=pending.prefix(upTo:i);pending.removeSubrange(...i)
                    guard let obj=try? JSONSerialization.jsonObject(with:row) as? [String:Any] else{continue}
                    DispatchQueue.main.async {
                        if self.quitting || p !== self.proc {return}
                        self.last=Date()
                        if let v=obj["totals"] as? [Int],let h=obj["hours"] as? [[Int]] {
                            self.latest=obj
                            let count=v.reduce(0,+), sum=h[0].dropFirst().reduce(0,+)
                            self.status.button?.title=" "+((obj["online"] as? Bool == true) ? "\(count)" : "—")+" / "+((obj["log"] as? Bool == true) ? "\(sum)" : "—")
                            self.status.button?.toolTip="AI 代理  ·  当前 / 本小时新增（点击打开流迹）"
                        }
                        if self.win.isVisible && !self.win.isMiniaturized {self.send(obj)}
                    }
                }
            }
        }
    }
    func send(_ obj:[String:Any]) {
        guard ready,let buf=try? JSONSerialization.data(withJSONObject:obj),let data=String(data:buf,encoding:.utf8) else{return}
        page.evaluateJavaScript("ingest("+data+")"){_,error in
            if let e=error {NSLog("%@",e.localizedDescription)}
            if self.test && !self.checked && self.latest != nil {
                self.checked=true
                DispatchQueue.main.asyncAfter(deadline:.now()+0.45){self.snapshot()}
            }
        }
    }
    func snapshot() {
        let i=fileIndex
        let mode: Theme = i == 4 ? .light : (i == 5 ? .system : .dark)
        guard let menu=appearanceButton?.menu else {print("Missing appearance menu");stop();return}
        menu.performActionForItem(at:mode.rawValue)
        precondition(theme == mode && appearanceMenus.allSatisfy{$0.item(at:mode.rawValue)?.state == .on})
        let expected=NSApp.effectiveAppearance.bestMatch(from:[.darkAqua,.aqua]) == .darkAqua
        precondition(i == 5 || expected == (i != 4))
        let command=["go(0)","go(1)","go(2)","go(3)","go(0);period(1);select(0);select(0);period(2);period(0)","go(0)"][i]
        let assertion = """
        ;(()=>{if(document.body.scrollWidth>innerWidth)throw Error('width')
        if(document.documentElement.classList.contains('dark')!==\(expected))throw Error('appearance')
        if(!window.localArtwork.every(s=>s.startsWith('data:image/png;base64,')))throw Error('icons')
        if(document.querySelectorAll('#services .brand').length!==3)throw Error('brand count')
        if(tab===0){
          const amount=()=>document.querySelectorAll('#stats .big')[2].textContent
          if(amount()!==fmt(total(D.dayTotals)))throw Error('rolling total')
          for(let g=0;g<4;g++){
            select(g)
            if(amount()!==fmt(D.dayTotals[g])||document.querySelectorAll('#services button')[g].lastElementChild.textContent!==amount()) throw Error('filtered total')
            select(g)
          }
        }
        if(tab===3&&document.querySelector('.daySum td:last-child').textContent!==fmt(total(D.dayTotals)))throw Error('hour table total')
        if(tab===0&&poolList().length){
          let pid=poolList()[0].pid, n=D.conns.filter(r=>r[1]==pid).length;
          choosePID(pid);
          if(document.querySelectorAll('#records tbody tr').length!==n) throw Error('PID mismatch')
          go(0)
        }
        return 'pass'
        })()
        """
        page.evaluateJavaScript(command+assertion){v,e in
            print("UI",i,v ?? "nil",e?.localizedDescription ?? "ok")
            DispatchQueue.main.asyncAfter(deadline:.now()+0.15){
                self.page.takeSnapshot(with:nil){im,err in
                    if let img=im,let t=img.tiffRepresentation,let rep=NSBitmapImageRep(data:t),let data=rep.representation(using:.png,properties:[:]){
                        try? data.write(to:self.root.deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("screen\(i).png"))
                    }
                    self.fileIndex+=1
                    if self.fileIndex==6 {self.stop()}else{self.snapshot()}
                }
            }
        }
    }
    func webView(_ webView:WKWebView,didFinish navigation:WKNavigation!){ready=true;syncAppearance();if let obj=latest {send(obj)}}
    func userContentController(_ u:WKUserContentController,didReceive m:WKScriptMessage){if m.body as? String=="export" {save()} else if let i=m.body as? Int, (0...3).contains(i){picker.selectedSegment=i}}
    @objc func save(){
        guard var obj=latest else{return}
        if var rows=obj["conns"] as? [[Any]] {
            for i in rows.indices{rows[i][2]="[hidden]"}
            obj["conns"]=rows
        }
        let panel=NSSavePanel();panel.nameFieldStringValue="FlowLens-\(Int(Date().timeIntervalSince1970)).json"
        panel.allowedContentTypes=[.json]
        panel.beginSheetModal(for:win){answer in
            guard answer == .OK, let url=panel.url else{return}
            do{try JSONSerialization.data(withJSONObject:obj,options:[.prettyPrinted,.sortedKeys]).write(to:url,options:.atomic)}
            catch{NSAlert(error:error).runModal()}
        }
    }
    @objc func show(){
        if win.isMiniaturized{win.deminiaturize(nil)}
        win.makeKeyAndOrderFront(nil);NSApp.activate(ignoringOtherApps:true)
        if let obj=latest {send(obj)}
    }
    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows flag:Bool)->Bool {show();return true}
    @objc func hide(){win.close()}
    @objc func stop(){NSApp.terminate(nil)}
    func applicationWillTerminate(_ n:Notification) {
        quitting=true
        if let p=proc,p.isRunning {
            p.terminate()
            let end=Date().addingTimeInterval(2.5)
            while p.isRunning && Date()<end {Thread.sleep(forTimeInterval:0.05)}
            if p.isRunning{kill(p.processIdentifier,SIGKILL)}
        }
    }
}
let app=NSApplication.shared
let delegate=App()
app.delegate=delegate
app.setActivationPolicy(.regular)
app.run()
