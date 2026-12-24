import sys,asyncio,subprocess
from playwright.async_api import async_playwright
mode=sys.argv[1]
async def main():
    async with async_playwright() as p:
        b=await p.chromium.launch(executable_path='/opt/pw-browsers/chromium' if False else None)
        pg=await b.new_page(viewport={'width':1080,'height':1920});await pg.goto('file:///home/claude/kimochi/page.html');await pg.evaluate('document.fonts.ready');await pg.wait_for_timeout(500)
        if mode=='test':
            for i,t in enumerate([6.2,4.9]):
                await pg.evaluate(f'setT({t})');await pg.screenshot(path=f't{i}.png')
        elif mode=='still':
            await pg.screenshot(path='still.png')
        else:
            n=round(32*60/112*24)
            f=subprocess.Popen(['ffmpeg','-v','error','-y','-f','image2pipe','-c:v','mjpeg','-r','24','-i','-','-c:v','libx264','-crf','17','-preset','medium','-vf','scale=in_color_matrix=bt601:in_range=pc:out_color_matrix=bt709:out_range=tv','-pix_fmt','yuv420p','-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709','-r','24','v.mp4'],stdin=subprocess.PIPE)
            for i in range(n):
                await pg.evaluate(f'setT({i/24})');f.stdin.write(await pg.screenshot(type='jpeg',quality=95))
            f.stdin.close();f.wait();print(n)
        await b.close()
asyncio.run(main())
