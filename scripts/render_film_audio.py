import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

film = Path(__file__).resolve().parents[1] / 'web/film'
scenes = json.loads((film / 'narration.json').read_text())
with TemporaryDirectory(prefix='falakus-audio-') as temp:
    directory = Path(temp)
    elapsed = 0
    concat = []
    for scene in scenes:
        stem = directory / scene['id']
        voice = stem.with_suffix('.aiff')
        wav = stem.with_suffix('.wav')
        subprocess.run(['say', '-v', 'Daniel', '-r', '155', '-o', str(voice), scene['text'].replace('E.N.V.I.S', 'E N V I S')], check=True)
        raw = subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', str(voice)], text=True)
        length = max(scene['minimum'], round(float(raw) + 1.00, 2))
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(voice), '-af',
                        f'adelay=300,apad,atrim=duration={length},volume=3dB', '-ar', '44100', '-ac', '1', str(wav)], check=True)
        concat.append(f"file '{wav}'")
        scene['start'] = round(elapsed, 2)
        scene['duration'] = length
        elapsed += length
        print(scene['id'], round(elapsed, 2), flush=True)
    index = directory / 'concat.txt'
    index.write_text('\n'.join(concat) + '\n')
    # A quiet original ambient pad under the narration.
    pad = '0.004*(sin(2*PI*110*t)+0.55*sin(2*PI*164.81*t)+0.22*sin(2*PI*220*t))*(0.72+0.28*sin(2*PI*0.16*t))'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(index),
                    '-f', 'lavfi', '-i', f'aevalsrc={pad}:s=44100:d={elapsed}',
                    '-filter_complex', '[1:a]afade=t=in:st=0:d=2,afade=t=out:st='+str(elapsed-3)+':d=3[bed];[0:a][bed]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.9:level=false',
                    '-q:a', '3', str(film / 'assets' / 'narration.mp3')], check=True)
(film / 'timeline.js').write_text('export default ' + json.dumps(scenes, ensure_ascii=False, indent=2) + ';\n')
