"""Work out which of Watchmode's viewing options apply in one TV market.

Watchmode only filters by DMA on Business plans, but every response says which market each
local channel belongs to, so the filtering is done here.
"""

from tools.dma import NAME_BY_DMA, Market

BROADCAST_NETWORKS = {
    'ABC', 'CBS', 'NBC', 'FOX', 'The CW', 'CW', 'ION', 'MyNetworkTV', 'PBS', 'Telemundo', 'Univision', 'UniMás',
}

AVAILABLE, CHECK, NOT_AVAILABLE = 'available', 'check', 'not available'


def get_options(event: dict, market: Market) -> dict:
    """TV channels and streaming services for a game, as seen from one market."""
    sources = event.get('sources', [])
    # Some services appear twice: once per channel, and once with no channel. The second adds nothing.
    with_channel = {s['provider_id'] for s in sources if s['network']}
    sources = [s for s in sources if s['network'] or s['provider_id'] not in with_channel]
    return {
        'tv_market': market.name,
        'tv_channels': _tv_channels(event, sources, market.dma),
        'streaming': [_streaming_option(source, event, market.dma) for source in sources],
    }


def _streaming_option(source: dict, event: dict, dma: str) -> dict:
    availability, reason = _availability(source, event, dma)
    # Plans and stations with a DMA are for that market only; those without one apply everywhere.
    local = [o for o in source['channel_package_options'] if o['dma'] == dma]
    everywhere = [o for o in source['channel_package_options'] if not o['dma']]
    plans = {o['package']['name'] for o in local + everywhere if o['package']}
    links = sorted(
        (link for link in source['links'] if link['platform'] == 'web'),
        key=lambda link: link['type'] != 'event',  # a link to the game itself comes first
    )
    option = {
        'service': source['provider_name'],
        'type': _service_type(source),
        'channel': _network(source),
        'local_station': _station(source, dma),
        # Watchmode's own labels for channel lineups aren't plans that people can buy.
        'plans': sorted(p for p in plans if 'Local Overlay' not in p and 'Channel Lineup' not in p),
        'link': links[0]['url'] if links else None,
        'availability': availability,
        'reason': reason,
    }
    return {key: value for key, value in option.items() if value}


def _service_type(source: dict) -> str | None:
    if source['is_live_tv_bundle']:
        return 'live TV bundle'
    if source['provider_type'] == 'tv_everywhere':
        return 'needs a TV provider login'
    # "free" can just mean the service has a free tier, so check what this game needs.
    if any(link['requires_subscription'] for link in source['links']):
        return 'subscription'
    return source['provider_type']


def _availability(source: dict, event: dict, dma: str) -> tuple[str, str | None]:
    """Whether a source works in this market, and why not if it doesn't."""
    source_dmas = _dmas(source)

    if source['location_restriction'] == 'out_of_market_only':  # e.g. NBA League Pass
        local_dmas = {d for s in event['sources'] if s['location_restriction'] == 'in_market_only' for d in _dmas(s)}
        if dma in local_dmas:
            return NOT_AVAILABLE, "Blacked out: the user is in one of the teams' local markets."
        return CHECK, "Blacked out, so it does not work, for anyone who lives in either team's local market."

    if source['location_restriction'] == 'in_market_only' or source['availability_scope'] == 'local':
        if dma in source_dmas:
            return AVAILABLE, None
        if source_dmas:
            return NOT_AVAILABLE, 'Only for ' + ', '.join(sorted(NAME_BY_DMA.get(d, d) for d in source_dmas))
        return CHECK, "Only for a team's local area, which isn't specified."

    all_local = source_dmas and all(o['dma'] for o in source['channel_package_options'])
    if all_local and dma not in source_dmas:
        return CHECK, 'Carried by local stations, but none is listed for this market.'
    if any(b['network_name'] == f"{source['provider_name']} (Local)" for b in event['broadcasts']):
        return CHECK, "Only for a local area, which isn't specified."
    return AVAILABLE, None


def _tv_channels(event: dict, sources: list[dict], dma: str) -> list[dict]:
    """Channels for people with cable, satellite or an antenna."""
    streaming_services = {s['provider_name'] for s in sources if s['provider_type'] != 'tv_everywhere'}
    channels = {}
    for broadcast in event['broadcasts']:
        name = broadcast['network_name'] or broadcast['channel_name']
        if not name or name.removesuffix(' (Local)') in streaming_services or broadcast['dma'] not in (None, dma):
            continue
        same_network = [s for s in sources if _network(s) == name]
        if same_network and all(_availability(s, event, dma)[0] == NOT_AVAILABLE for s in same_network):
            continue  # another market's local channel

        channel = {'name': name}
        if name in BROADCAST_NETWORKS:
            stations = [_station(s, dma) for s in same_network]
            channel['local_station'] = next(filter(None, stations), 'not listed for this market')
            channel['free_with_antenna'] = True
        elif name == 'ESPN Unlimited':
            channel['note'] = 'national streaming plan, watched in the ESPN app'
        elif not same_network:
            channel['availability'] = CHECK
            channel['reason'] = "Area unknown. May be a regional channel that the user doesn't get."
        channels[name] = channel
    return list(channels.values())


def _network(source: dict) -> str | None:
    return source['network']['name'] if source['network'] else None


def _dmas(source: dict) -> set[str]:
    return {o['dma'] for o in source['channel_package_options'] if o['dma']}


def _station(source: dict, dma: str) -> str | None:
    """The local station's own name, e.g. WLS-TV for ABC in Chicago."""
    names = [o['channel']['name'] for o in source['channel_package_options'] if o['dma'] == dma and o['channel']]
    return next((name for name in names if name != _network(source)), None)
