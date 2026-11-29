from pydantic_xml import BaseXmlModel, element
from pytest_snapshot.plugin import Snapshot

from rarbg_local.providers.luna import Movie

xml = '''
<Root>
    <Movie>
        <Movie_Index>1</Movie_Index>
        <Movie_Rating_Code>M</Movie_Rating_Code>
        <Movie_Name>100 Nights of Hero</Movie_Name>
        <Movie_Abbreviation>100 Nights Hero</Movie_Abbreviation>
        <Movie_Code>100NIGHTSH</Movie_Code>
        <Movie_Distributor_Code>ROADSHO</Movie_Distributor_Code>
        <Movie_Length>91</Movie_Length>
        <Movie_Synopsis>
        When a charming house guest arrives at a remote castle.
        </Movie_Synopsis>
        <Movie_Release_Date>2025-12-05 06:00:00.000</Movie_Release_Date>
        <Movie_Memo_Title>100 Nights of Hero</Movie_Memo_Title>
        <Movie_Reference_Number>3093</Movie_Reference_Number>
        <Movie_Genre>New Release</Movie_Genre>
        <Movie_IMDB_ID>tt33350512</Movie_IMDB_ID>
        <Movie_TMDb_ID>1354518</Movie_TMDb_ID>
        <Movie_URL>https://www.movietkts.com.au/Luna-Leederville/100NIGHTSH</Movie_URL>
    </Movie>
</Root>
'''


class Root(BaseXmlModel):
    movie: Movie = element('Movie')


def test_luna_provider(snapshot: Snapshot) -> None:
    snapshot.assert_match(
        Root.from_xml(xml).model_dump_json(indent=2),
        'luna.json',
    )
