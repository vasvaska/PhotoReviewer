"""Explicit GPS review changes; no coordinate inference or external services."""
import math

FIELDS=('latitude','longitude')
TAGS=('GPS:GPSLatitude','GPS:GPSLongitude','GPS:GPSLatitudeRef','GPS:GPSLongitudeRef',
      'XMP-exif:GPSLatitude','XMP-exif:GPSLongitude')

def coordinates(item):
    g=item.get('gps',{})
    result={}
    for field,tag,negative in [('latitude','GPSLatitude','S'),('longitude','GPSLongitude','W')]:
        value=g.get('Composite:'+tag,g.get('GPS:'+tag,g.get('XMP-exif:'+tag)))
        if value is None:result[field]='';continue
        value=float(value)
        if 'Composite:'+tag not in g and str(g.get('GPS:'+tag+'Ref','')).upper()==negative:value=-abs(value)
        result[field]=format(value,'.10g')
    if any(result[f]=='' for f in FIELDS):return dict.fromkeys(FIELDS,'')
    return result

def validate(changes):
    if not any(f in changes for f in FIELDS):return
    if not all(f in changes for f in FIELDS):raise ValueError('Provide latitude and longitude together')
    for field,limit in [('latitude',90),('longitude',180)]:
        value=changes[field].strip()
        if value:
            try:number=float(value)
            except ValueError:raise ValueError('Invalid '+field)
            if not math.isfinite(number) or abs(number)>limit:raise ValueError('Invalid '+field)
            value=format(number,'.10g')
        changes[field]=value
    if bool(changes['latitude']) != bool(changes['longitude']):raise ValueError('Provide both GPS coordinates, or leave both empty')

def arguments(values):
    lat,lng=(values[f] for f in FIELDS)
    if not lat:return ['-'+tag+'=' for tag in TAGS],dict.fromkeys(TAGS,None)
    lat,lng=float(lat),float(lng)
    expected=dict(zip(TAGS,[abs(lat),abs(lng),'S' if lat<0 else 'N','W' if lng<0 else 'E',lat,lng]))
    return ['-'+tag+'#='+str(value) for tag,value in expected.items()],expected

def matches(actual,expected):
    if isinstance(expected,(float,int)):
        try:return math.isclose(float(actual),expected,abs_tol=1e-7,rel_tol=0)
        except (ValueError,TypeError):return False
    return str(actual)==expected
