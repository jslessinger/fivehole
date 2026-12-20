#!/usr/bin/env python3
"""Rebuild data.json for Five Hole from nflverse's free public data.

Downloads this season's weekly player stats, play-by-play (to strip kneel-downs),
injury reports, weekly rosters, depth charts and the schedule, then writes
data.json next to index.html. Run it from the repository root:

    python scripts/build_data.py
"""
import os, sys, json, datetime, tempfile, urllib.request
import pandas as pd

ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT=os.path.join(ROOT,'data.json')
today=datetime.date.today()
SEASON=int(os.environ.get('SEASON') or (today.year if today.month>=8 else today.year-1))
AS_OF=today.strftime('%b %-d, %Y')
REL='https://github.com/nflverse/nflverse-data/releases/download'
FILES={
  'w.csv':f'{REL}/stats_player/stats_player_week_{SEASON}.csv',
  'pbp.csv.gz':f'{REL}/pbp/play_by_play_{SEASON}.csv.gz',
  'inj.csv':f'{REL}/injuries/injuries_{SEASON}.csv',
  'ros.csv':f'{REL}/weekly_rosters/roster_weekly_{SEASON}.csv',
  'dc.csv':f'{REL}/depth_charts/depth_charts_{SEASON}.csv',
  'games.csv':'https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv',
}
# optional: snap counts (PFR via nflverse) and per-play participation (who was on the field).
# Participation for the current season is often published late or not at all; without it routes are left out.
OPTIONAL={
  'snaps.csv':f'{REL}/snap_counts/snap_counts_{SEASON}.csv',
  'part.csv':f'{REL}/pbp_participation/pbp_participation_{SEASON}.csv',
}
tmp=tempfile.mkdtemp()
os.chdir(tmp)
for name,url in FILES.items():
    print('downloading',url,flush=True)
    req=urllib.request.Request(url,headers={'User-Agent':'fivehole-builder'})
    with urllib.request.urlopen(req,timeout=300) as r, open(name,'wb') as f:
        f.write(r.read())
for name,url in OPTIONAL.items():
    try:
        req=urllib.request.Request(url,headers={'User-Agent':'fivehole-builder'})
        with urllib.request.urlopen(req,timeout=300) as r, open(name,'wb') as f:
            f.write(r.read())
        print('downloaded',url,flush=True)
    except Exception as e:  # noqa: BLE001
        print('optional file not available:',url,e,flush=True)

d=pd.read_csv('w.csv',low_memory=False).copy()
# remove kneel-downs
p=pd.read_csv('pbp.csv.gz',usecols=['game_id','play_id','week','qb_kneel','qb_dropback','rusher_player_id','rushing_yards','receiver_player_id','receiving_yards'],low_memory=False)
# longest rush / reception per player per week (kneel-downs excluded)
LONG_RU=p[(p.qb_kneel!=1)&p.rusher_player_id.notna()].groupby(['rusher_player_id','week']).rushing_yards.max().to_dict()
LONG_RE=p[p.receiver_player_id.notna()&p.receiving_yards.notna()].groupby(['receiver_player_id','week']).receiving_yards.max().to_dict()
def lng(tbl,pid,wk):
    v=tbl.get((pid,wk))
    return None if v is None or pd.isna(v) else int(v)
k=p[p.qb_kneel==1].groupby(['rusher_player_id','week']).agg(kc=('qb_kneel','size'),ky=('rushing_yards','sum')).reset_index()
d=d.merge(k,how='left',left_on=['player_id','week'],right_on=['rusher_player_id','week'])
d['kc']=d.kc.fillna(0); d['ky']=d.ky.fillna(0)
print('kneels removed:',int(d.kc.sum()),'of',len(p[p.qb_kneel==1]),'yards',d.ky.sum())
d['carries']=d.carries.fillna(0)-d.kc; d['rushing_yards']=d.rushing_yards.fillna(0)-d.ky
d['pos']=d.position.replace({'FB':'RB','HB':'RB'})
d=d[d.pos.isin(['QB','RB','WR','TE'])].fillna(0).copy()
wr=d[d.pos=='WR'].copy()
wr=wr.join(wr.groupby(['team','player_display_name']).targets.sum().rename('st'),on=['team','player_display_name'])
# depth-chart snapshots: rank in effect on game day
dc=pd.read_csv('dc.csv',low_memory=False); dc['day']=dc.dt.str[:10]
dc=dc[dc.pos_abb.isin(['WR','RB','TE','QB'])].groupby(['day','team','pos_abb','gsis_id']).pos_rank.min().reset_index()
DAYS=sorted(dc.day.unique())
_gs=pd.read_csv('games.csv');_gs=_gs[(_gs.season==SEASON)&(_gs.game_type=='REG')]
gday={}
for r in _gs.itertuples(): gday[(r.week,r.home_team)]=r.gameday; gday[(r.week,r.away_team)]=r.gameday
import bisect
_dcidx={k:dict(zip(v.gsis_id,v.pos_rank)) for k,v in dc.groupby(['day','team','pos_abb'])}
def depth(day,team,pos):
    i=bisect.bisect_right(DAYS,day)-1
    while i>=0:
        m=_dcidx.get((DAYS[i],team,pos))
        if m: return m
        i-=1
    return {}
wr['dr']=[depth(gday.get((w,t),f'{SEASON+1}-12-31'),t,'WR').get(pid,999) for w,t,pid in zip(wr.week,wr.team,wr.player_id)]
wr=wr.sort_values(['team','week','dr','st'],ascending=[True,True,True,False])
wr['role']=(wr.groupby(['team','week']).cumcount()+1).clip(upper=3)
def agg(key):
    out={}
    for (t,w),x in d.groupby([key,'week']):
        r=x[x.pos=='RB'];wx=x[x.pos=='WR'];te=x[x.pos=='TE'];qb=x[x.pos=='QB']
        v=[r.rushing_yards.sum(),r.carries.sum(),r.rushing_tds.sum(),r.receiving_yards.sum(),r.receptions.sum(),r.receiving_tds.sum(),
           wx.receiving_yards.sum(),wx.receptions.sum(),wx.targets.sum(),wx.receiving_tds.sum(),
           te.receiving_yards.sum(),te.receptions.sum(),te.targets.sum(),te.receiving_tds.sum(),qb.rushing_yards.sum()]
        ww=wr[(wr[key]==t)&(wr.week==w)]
        for ro in (1,2,3):
            y=ww[ww.role==ro]; v+=[y.receiving_yards.sum(),y.receptions.sum(),y.targets.sum(),y.receiving_tds.sum()]
        v.append(qb.carries.sum())
        # QB passing (indexes 28-32): yards, attempts, completions, TDs, interceptions
        v+=[qb.passing_yards.sum(),qb.attempts.sum(),qb.completions.sum(),qb.passing_tds.sum(),qb.passing_interceptions.sum()]
        out.setdefault(t,{})[int(w)]=[int(round(a)) for a in v]
    return out
de=agg('opponent_team'); of=agg('team')
# ---- usage: target share, snaps, routes (per player per week) ----
TEAM_TGT=d.groupby(['team','week']).targets.sum().to_dict()
SNAP={}; TEAM_SNAPS={}
try:
    _r=pd.read_csv('ros.csv',low_memory=False)
    _pfr=_r.dropna(subset=['pfr_id']).drop_duplicates('pfr_id').set_index('pfr_id').gsis_id.to_dict()
    sn=pd.read_csv('snaps.csv'); sn=sn[(sn.game_type=='REG')&(sn.offense_snaps>0)].copy()
    sn['gsis']=sn.pfr_player_id.map(_pfr)
    for r in sn.itertuples():
        if r.offense_pct>0:
            k=(r.team,int(r.week)); TEAM_SNAPS[k]=max(TEAM_SNAPS.get(k,0),int(round(r.offense_snaps/r.offense_pct)))
        if isinstance(r.gsis,str): SNAP[(r.gsis,int(r.week))]=int(r.offense_snaps)
    print('snap counts:',len(SNAP),'player-games',flush=True)
except Exception as e:  # noqa: BLE001
    print('snap counts skipped:',e,flush=True)
ROUTES={}
try:
    pt=pd.read_csv('part.csv',usecols=['nflverse_game_id','play_id','offense_players'],low_memory=False)
    db=p[p.qb_dropback==1][['game_id','play_id','week']]
    pt=pt.merge(db,left_on=['nflverse_game_id','play_id'],right_on=['game_id','play_id'])
    pt=pt.assign(pid=pt.offense_players.fillna('').str.split(';')).explode('pid')
    ROUTES={(a,int(b)):int(c) for (a,b),c in pt[pt.pid!=''].groupby(['pid','week']).size().items()}
    print('routes (dropbacks on the field):',len(ROUTES),'player-games',flush=True)
except Exception as e:  # noqa: BLE001
    print('routes skipped:',e,flush=True)
PWEEKS=d.groupby(['team','player_id']).week.apply(lambda x:sorted(set(int(v) for v in x))).to_dict()
def usage(t,pid,tg):
    wks=PWEEKS.get((t,pid),[])
    tt=sum(TEAM_TGT.get((t,w),0) for w in wks)
    sn=[SNAP[(pid,w)] for w in wks if (pid,w) in SNAP]
    ts=sum(TEAM_SNAPS.get((t,w),0) for w in wks if (pid,w) in SNAP)
    ro=sum(ROUTES.get((pid,w),0) for w in wks if (pid,w) in SNAP and (pid,w) in ROUTES)
    snr=sum(SNAP[(pid,w)] for w in wks if (pid,w) in SNAP and (pid,w) in ROUTES)
    return [round(tg/tt,3) if tt else None, round(sum(sn)/ts,3) if ts else None, round(ro/snr,3) if snr else None]
players={}
s=d.groupby(['team','pos','player_id','player_display_name']).agg(g=('week','nunique'),ry=('rushing_yards','sum'),cy=('receiving_yards','sum'),c=('carries','sum'),rec=('receptions','sum'),tg=('targets','sum'),
  py=('passing_yards','sum'),pa=('attempts','sum'),pc=('completions','sum'),ptd=('passing_tds','sum'),pint=('passing_interceptions','sum')).reset_index()
s['tot']=s.ry+s.cy
TODAY=DAYS[-1]
_ros=pd.read_csv('ros.csv',low_memory=False); _ros=_ros[_ros.week==_ros.groupby('team').week.transform('max')]
rname=dict(zip(_ros.gsis_id,_ros.full_name))
for t in sorted(d.team.unique()):
    for po in ['QB','RB','WR','TE']:
        x=s[(s.team==t)&(s.pos==po)].copy()
        cur=depth(TODAY,t,po)
        x['dr']=x.player_id.map(lambda p:cur.get(p,999))
        # depth-chart players with no stats for this team yet
        extra=[(pid,rk) for pid,rk in cur.items() if pid not in set(x.player_id) and rk<= {'QB':1,'RB':2,'WR':3,'TE':1}[po]]
        for pid,rk in extra:
            x=pd.concat([x,pd.DataFrame([{'team':t,'pos':po,'player_id':pid,'player_display_name':rname.get(pid,pid),'g':0,'ry':0,'cy':0,'c':0,'rec':0,'tg':0,'py':0,'pa':0,'pc':0,'ptd':0,'pint':0,'tot':0,'dr':rk}])])
        x=x.sort_values(['dr',{'WR':'tg','QB':'pa'}.get(po,'tot')],ascending=[True,False]).head({'QB':3,'WR':7,'RB':5,'TE':4}[po])
        # [name, games, rushYds, recYds, carries, rec, targets, id, depth, passYds, att, cmp, passTD, int]
        # usage (WR/TE/RB): [14] target share, [15] snap share, [16] routes run per snap
        players.setdefault(t,{})[po]=[[n,int(g),int(ry),int(cy),int(c),int(rec),int(tg),pid,int(dr),int(py),int(pa),int(pc),int(ptd),int(pint)]+usage(t,pid,tg)
            for pid,n,g,ry,cy,c,rec,tg,dr,py,pa,pc,ptd,pint in x[['player_id','player_display_name','g','ry','cy','c','rec','tg','dr','py','pa','pc','ptd','pint']].values]
# per-player game logs for everyone listed in the player cards
# row: [week, opp, home(1/0), car, rushYds, rushTD, rushLong, tgt, rec, recYds, recTD, recLong, cmp, att, passYds, passTD, int]
_home={}
for r in _gs.itertuples(): _home[(r.week,r.home_team)]=1; _home[(r.week,r.away_team)]=0
_want={p[7] for P in players.values() for lst in P.values() for p in lst}
plog={}
for r in d[d.player_id.isin(_want)].sort_values('week').itertuples():
    wk=int(r.week); lv=lambda tbl: (lambda v: None if v is None or pd.isna(v) else int(v))(tbl.get((r.player_id,wk)))
    plog.setdefault(r.player_id,[]).append([wk,r.opponent_team,_home.get((wk,r.team),0),int(r.carries),int(round(r.rushing_yards)),int(r.rushing_tds),
        lv(LONG_RU) if r.carries>0 else None,int(r.targets),int(r.receptions),int(r.receiving_yards),int(r.receiving_tds),lv(LONG_RE) if r.receptions>0 else None,
        int(r.completions),int(r.attempts),int(r.passing_yards),int(r.passing_tds),int(r.passing_interceptions),
        int(TEAM_TGT.get((r.team,wk),0)),SNAP.get((r.player_id,wk)),TEAM_SNAPS.get((r.team,wk)) if (r.player_id,wk) in SNAP else None,
        ROUTES.get((r.player_id,wk)) if (r.player_id,wk) in SNAP and (r.player_id,wk) in ROUTES else None])

# availability for current week
gs=pd.read_csv('games.csv');gs=gs[(gs.season==SEASON)&(gs.game_type=='REG')]
_left=gs[gs.home_score.isna()]
CUR=int(_left.week.min()) if len(_left) else int(gs.week.max())
inj=pd.read_csv('inj.csv'); inj=inj[(inj.week==CUR)&inj.report_status.notna()]
ros=pd.read_csv('ros.csv',low_memory=False)
# nflverse's weekly roster file sometimes lags for a few teams, so use each team's own latest week
ros=ros[ros.week==ros.groupby('team').week.transform('max')]
# a player on two teams' latest rosters (one team's file lagging) belongs to the newer one
ros=ros.sort_values('week')
rteam=dict(zip(ros.gsis_id,ros.team)); rstat=dict(zip(ros.gsis_id,ros.status))
ROS_TEAMS=set(ros.team)
ROS_CURRENT=set(ros[ros.week==ros.week.max()].team)  # teams whose roster is up to date
istat=dict(zip(inj.gsis_id,inj.report_status)); iinj=dict(zip(inj.gsis_id,inj.report_primary_injury.fillna('')))
status={}
for t,P in players.items():
    for po,lst in P.items():
        for p in lst:
            pid=p[7]; st=None
            if rstat.get(pid)=='RES': st='IR'
            elif pid in rteam and rteam[pid]!=t: st='Traded'
            elif rstat.get(pid) in ('CUT','RET') or (pid not in rteam and t in ROS_TEAMS): st='Released'
            elif rstat.get(pid) in ('INA','DEV','EXE','TRT') and t in ROS_CURRENT: st='Inactive'
            # This week's injury report is newer than the weekly roster snapshot. A player listed as IR who shows
            # up on it has been designated to return (or activated), so the report's status wins.
            if pid in istat and st not in ('Traded','Released'): st=istat[pid]
            # keyed by team: a traded player is listed under both teams, and only the old team's entry is 'Traded'
            if st: status.setdefault(t,{})[pid]=[st,iinj.get(pid,'')]
# ---- kickers: field goals and extra points ----
# kick.team[t]['off'|'def'][week] = [FG made, FG att, XP made, XP att, long FG]  (kicking by t / allowed by t's defense)
# kick.players[t] = [[name, id, games, FGM, FGA, XPM, XPA, long]]   kick.log[id] = [[wk, opp, home, FGM, FGA, XPM, XPA, long]]
kick={'team':{},'players':{},'log':{}}
try:
    kw=pd.read_csv('w.csv',low_memory=False)
    if 'season_type' in kw.columns: kw=kw[kw.season_type=='REG']
    kw=kw[(kw.position=='K')&((kw.fg_att.fillna(0)>0)|(kw.pat_att.fillna(0)>0))].copy()
    for c in ['fg_made','fg_att','pat_made','pat_att']: kw[c]=kw[c].fillna(0).astype(int)
    for (t,wk),x in kw.groupby(['team','week']):
        o=x.opponent_team.iloc[0]; wk=int(wk)
        lg=x.fg_long.max(); lg=None if pd.isna(lg) else int(lg)
        v=[int(x.fg_made.sum()),int(x.fg_att.sum()),int(x.pat_made.sum()),int(x.pat_att.sum()),lg]
        kick['team'].setdefault(t,{'off':{},'def':{}})['off'][str(wk)]=v
        kick['team'].setdefault(o,{'off':{},'def':{}})['def'][str(wk)]=v
    for (t,pid,n),x in kw.groupby(['team','player_id','player_display_name']):
        lg=x.fg_long.max()
        kick['players'].setdefault(t,[]).append([n,pid,int(len(x)),int(x.fg_made.sum()),int(x.fg_att.sum()),int(x.pat_made.sum()),int(x.pat_att.sum()),None if pd.isna(lg) else int(lg)])
    for t in kick['players']: kick['players'][t].sort(key=lambda r:-(r[4]+r[6]))
    for r in kw.sort_values('week').itertuples():
        wk=int(r.week)
        kick['log'].setdefault(r.player_id,[]).append([wk,r.opponent_team,_home.get((wk,r.team),0),r.fg_made,r.fg_att,r.pat_made,r.pat_att,None if pd.isna(r.fg_long) else int(r.fg_long)])
    # availability, same rules as the other positions
    for t,L in kick['players'].items():
        for k_ in L:
            pid=k_[1]; st=None
            if rstat.get(pid)=='RES': st='IR'
            elif pid in rteam and rteam[pid]!=t: st='Traded'
            elif rstat.get(pid) in ('CUT','RET') or (pid not in rteam and t in ROS_TEAMS): st='Released'
            if pid in istat and st not in ('Traded','Released'): st=istat[pid]
            if st: status.setdefault(t,{})[pid]=[st,iinj.get(pid,'')]
    print('kickers:',sum(len(v) for v in kick['players'].values()),flush=True)
except Exception as e:  # noqa: BLE001
    print('kickers skipped:',e,flush=True)
dinj={}
dpos={'CB':'DB','S':'DB','SAF':'DB','DB':'DB','FS':'DB','SS':'DB','LB':'LB','ILB':'LB','OLB':'LB','MLB':'LB','DE':'DL','DT':'DL','NT':'DL','DL':'DL'}
for r in inj.itertuples():
    if r.position in dpos:
        dinj.setdefault(r.team,[]).append([r.full_name,r.position,dpos[r.position],r.report_status,'' if pd.isna(r.report_primary_injury) else r.report_primary_injury])
g=pd.read_csv('games.csv');g=g[(g.season==SEASON)&(g.game_type=='REG')]
data={'asOf':AS_OF,'season':SEASON,'throughWeek':int(d.week.max()),'def':de,'off':of,'players':players,'status':status,'dinj':dinj,'plog':plog,'kick':kick,'injWeek':CUR,
 'schedule':[[int(r.week),r.gameday,r.away_team,r.home_team,None if pd.isna(r.home_score) else [int(r.away_score),int(r.home_score)],r.gametime] for r in g.itertuples()]}
json.dump(data,open('data.json','w'),separators=(',',':'))

logr={}
def nm(n): return n.replace('.', '. ',1) if '. ' not in n else n
def iv(v): return None if v is None or pd.isna(v) else int(v)
for (t,w),x in d.groupby(['opponent_team','week']):
    ru=x[(x.pos.isin(['RB','QB']))&(x.carries>0)].copy()
    ru['o']=ru.pos.map({'RB':0,'QB':1})
    ru=ru.sort_values(['o','rushing_yards'],ascending=[True,False])
    ru['lg']=[lng(LONG_RU,pid,int(w)) for pid in ru.player_id]
    ww=wr[(wr.opponent_team==t)&(wr.week==w)&(wr.targets>0)][['player_id','player_name','role','targets','receptions','receiving_yards','receiving_tds']].copy()
    ww['lab']=ww.role.map({1:'WR1',2:'WR2',3:'WR3+'})
    ot=x[(x.pos.isin(['RB','TE']))&(x.targets>0)][['player_id','player_name','pos','targets','receptions','receiving_yards','receiving_tds']].copy().rename(columns={'pos':'lab'})
    re=pd.concat([ot,ww.drop(columns='role')])
    re['o']=re.lab.map({'RB':0,'WR1':1,'WR2':2,'WR3+':3,'TE':4})
    re=re.sort_values(['o','receiving_yards'],ascending=[True,False])
    re['lg']=[lng(LONG_RE,pid,int(w)) if rc>0 else None for pid,rc in zip(re.player_id,re.receptions)]
    pa=x[(x.pos=='QB')&(x.attempts>0)].sort_values('attempts',ascending=False)
    logr.setdefault(t,{})[int(w)]={
      'pa':[[nm(r.player_name),int(r.attempts),int(r.completions),int(round(r.passing_yards)),int(r.passing_tds),int(r.passing_interceptions)] for r in pa.itertuples()],
      # ru: [name, pos, att, yds, td, long]   re: [name, role, tgt, rec, yds, td, long]
      'ru':[[nm(r.player_name),r.pos,int(r.carries),int(round(r.rushing_yards)),int(r.rushing_tds),iv(r.lg)] for r in ru.itertuples()],
      're':[[nm(r.player_name),r.lab,int(r.targets),int(r.receptions),int(r.receiving_yards),int(r.receiving_tds),iv(r.lg)] for r in re.itertuples()]}
data['logr']=logr
data['usage']={'snaps':bool(SNAP),'routes':bool(ROUTES)}

# ---- game-day weather (Open-Meteo, free, no key): kickoff hour and the three hours after ----
STADIUMS={  # name: (lat, lon, roof) roof: open | dome | retractable
 'AT&T Stadium':(32.7473,-97.0945,'retractable'),'Acrisure Stadium':(40.4468,-80.0158,'open'),'Allegiant Stadium':(36.0909,-115.1833,'dome'),
 'Bank of America Stadium':(35.2258,-80.8528,'open'),'Caesars Superdome':(29.9511,-90.0812,'dome'),'Empower Field at Mile High':(39.7439,-105.0201,'open'),
 'Estadio Banorte':(19.3029,-99.1505,'open'),'Estadio Azteca':(19.3029,-99.1505,'open'),'EverBank Stadium':(30.3239,-81.6373,'open'),
 'FC Bayern Munich Stadium':(48.2188,11.6247,'open'),'Allianz Arena':(48.2188,11.6247,'open'),'Ford Field':(42.3400,-83.0456,'dome'),
 'GEHA Field at Arrowhead Stadium':(39.0489,-94.4839,'open'),'Gillette Stadium':(42.0909,-71.2643,'open'),'Hard Rock Stadium':(25.9580,-80.2389,'open'),
 'Highmark Stadium':(42.7738,-78.7870,'open'),'Huntington Bank Field':(41.5061,-81.6995,'open'),'Lambeau Field':(44.5013,-88.0622,'open'),
 "Levi's Stadium":(37.4030,-121.9700,'open'),'Lincoln Financial Field':(39.9008,-75.1675,'open'),'Lucas Oil Stadium':(39.7601,-86.1639,'retractable'),
 'Lumen Field':(47.5952,-122.3316,'open'),'M&T Bank Stadium':(39.2780,-76.6227,'open'),'Maracana Stadium':(-22.9122,-43.2302,'open'),
 'Melbourne Cricket Ground':(-37.8200,144.9834,'open'),'Mercedes-Benz Stadium':(33.7553,-84.4006,'retractable'),'MetLife Stadium':(40.8135,-74.0745,'open'),
 'Nissan Stadium':(36.1665,-86.7713,'open'),'Northwest Stadium':(38.9078,-76.8645,'open'),'Paycor Stadium':(39.0955,-84.5161,'open'),
 'Raymond James Stadium':(27.9759,-82.5033,'open'),'Reliant Stadium':(29.6847,-95.4107,'retractable'),'NRG Stadium':(29.6847,-95.4107,'retractable'),
 'SoFi Stadium':(33.9535,-118.3392,'dome'),'Soldier Field':(41.8623,-87.6167,'open'),'Stade de France':(48.9245,2.3602,'open'),
 'State Farm Stadium':(33.5276,-112.2626,'retractable'),'Tottenham Hotspur Stadium':(51.6043,-0.0664,'open'),'U.S. Bank Stadium':(44.9737,-93.2581,'dome'),
 'Wembley Stadium':(51.5560,-0.2796,'open'),'Bernabeu':(40.4531,-3.6883,'open'),'Santiago Bernabeu':(40.4531,-3.6883,'open'),
}
HOURLY='temperature_2m,apparent_temperature,precipitation_probability,precipitation,rain,snowfall,weather_code,cloud_cover,wind_speed_10m,wind_gusts_10m'
weather={}
try:
    _wg=pd.read_csv('games.csv'); _wg=_wg[(_wg.season==SEASON)&(_wg.game_type=='REG')]
    soon=_wg[_wg.home_score.isna()].copy()
    soon=soon[pd.to_datetime(soon.gameday)<=pd.Timestamp(today)+pd.Timedelta(days=15)]
    for r in soon.itertuples():
        key=f'{int(r.week)}-{r.away_team}-{r.home_team}'
        st=STADIUMS.get(str(r.stadium))
        roof=str(r.roof) if isinstance(r.roof,str) else ''
        if not st:
            weather[key]={'roof':roof or 'unknown','stadium':str(r.stadium),'hours':[],'note':'No location on file for this stadium.'}
            continue
        lat,lon,kind=st
        indoor=roof in ('dome','closed') or kind=='dome'
        w={'roof':'dome' if kind=='dome' else ('closed' if roof=='closed' else ('retractable' if kind=='retractable' else 'open')),'stadium':str(r.stadium),'hours':[]}
        if indoor:
            weather[key]=w; continue
        hh=int(str(r.gametime).split(':')[0]) if isinstance(r.gametime,str) else 13
        url=(f'https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&hourly={HOURLY}'
             f'&temperature_unit=fahrenheit&wind_speed_unit=mph&precipitation_unit=inch&timezone=America%2FNew_York'
             f'&start_date={r.gameday}&end_date={r.gameday}')
        try:
            req=urllib.request.Request(url,headers={'User-Agent':'fivehole-builder'})
            with urllib.request.urlopen(req,timeout=30) as resp: H=json.load(resp)['hourly']
            for i,tm in enumerate(H['time']):
                h=int(tm[11:13])
                if hh<=h<=hh+3:
                    v=lambda k:(H.get(k) or [None]*len(H['time']))[i]
                    w['hours'].append({'t':tm[11:16],'temp':v('temperature_2m'),'feels':v('apparent_temperature'),'pop':v('precipitation_probability'),
                        'precip':v('precipitation'),'rain':v('rain'),'snow':v('snowfall'),'code':v('weather_code'),'cloud':v('cloud_cover'),
                        'wind':v('wind_speed_10m'),'gust':v('wind_gusts_10m')})
        except Exception as e:  # noqa: BLE001
            w['note']=f'Forecast unavailable ({type(e).__name__}).'
        weather[key]=w
    print('weather:',sum(1 for x in weather.values() if x['hours']),'outdoor forecasts,',len(weather),'games',flush=True)
except Exception as e:  # noqa: BLE001
    print('weather skipped:',e,flush=True)
data['weather']=weather
data['weatherAsOf']=datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%MZ')


with open(OUT,'w') as f:
    json.dump(data,f,separators=(',',':'),allow_nan=False)
print(f'wrote {OUT}: season {SEASON}, through week {data["throughWeek"]}, injury week {CUR}, as of {AS_OF}')
