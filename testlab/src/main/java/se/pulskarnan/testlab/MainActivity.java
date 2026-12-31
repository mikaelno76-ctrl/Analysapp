package se.pulskarnan.testlab;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ContentValues;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.provider.MediaStore;
import android.view.View;
import android.widget.*;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.UUID;

public class MainActivity extends Activity {
    private static final int PICK=20, RESULT=21, MAX=100*1024*1024;
    private static final String DIR="Download/PulskarnanTestLab/";
    private LinearLayout layout;
    private EditText host;
    private CheckBox permission;
    private TextView status, command, report, history;
    private Button copy;
    private String selectedKind="video", id="", kind="", resultId="";
    private SharedPreferences prefs;
    private boolean busy=false;
    private int dp(float n){return Math.round(n*getResources().getDisplayMetrics().density);}
    private static final int BG=0xff121a20, PANEL=0xff1d2b33, TEXT=0xffe6eef1, MUTED=0xffa5bcc5, GREEN=0xffa3e6ba;
    @Override public void onCreate(Bundle b){
        super.onCreate(b);
        prefs=getSharedPreferences("lab",MODE_PRIVATE);
        ScrollView scroll=new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(BG);
        layout=new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(dp(20),dp(34),dp(20),dp(38));
        scroll.addView(layout);
        setContentView(scroll);
        heading("Pulskärnan",30,GREEN);
        heading("Test Lab",34,TEXT);
        caption("Lokala tester · Raspberry Pi");
        section("1. Anslutning");
        caption("Samma SSH-adress som i Termux. Ändra den om Pi byter nätverk.");
        host=new EditText(this);
        host.setSingleLine(true); host.setText(prefs.getString("host","mikael@192.168.50.36"));
        host.setTextColor(TEXT); host.setHintTextColor(MUTED); host.setHint("användare@Pi-adress");
        layout.addView(host);
        section("2. Välj material");
        permission=new CheckBox(this);
        permission.setText("Jag har rätt att använda filen och deltagarna har godkänt testet där det behövs.");
        permission.setTextColor(TEXT); layout.addView(permission);
        LinearLayout row=new LinearLayout(this); row.setOrientation(LinearLayout.HORIZONTAL); layout.addView(row);
        smallButton(row,"Ljud",()->pick("audio"));
        smallButton(row,"Video",()->pick("video"));
        smallButton(row,"Bild",()->pick("image"));
        status=caption("Ingen testfil vald.");
        section("3. Kör på Pi");
        caption("Kopiera kommandot. Klistra in i telefonens lokala Termux, inte i en redan öppen SSH-session.");
        command=text("",14,TEXT); command.setTypeface(Typeface.MONOSPACE);
        command.setTextIsSelectable(true); panel(command);
        copy=button("Kopiera Termux-kommando",()->copyCommand());
        copy.setEnabled(false);
        section("4. Läs resultat och bedöm");
        button("Öppna resultatsfil",()->{
            Intent i=new Intent(Intent.ACTION_OPEN_DOCUMENT); i.setType("*/*"); i.addCategory(Intent.CATEGORY_OPENABLE);
            startActivityForResult(i,RESULT);
        });
        report=text("Välj den JSON-fil som kommandot skapar.",15,TEXT); report.setTextIsSelectable(true); panel(report);
        LinearLayout ratings=new LinearLayout(this); ratings.setOrientation(LinearLayout.VERTICAL); layout.addView(ratings);
        for(String rating:new String[]{"Korrekt","Delvis korrekt","Felaktigt","Missade förändring","Falskt larm"}){
            smallButton(ratings,rating,()->rate(rating));
        }
        history=caption(""); updateHistory();
        if(b!=null){
            id=b.getString("id",""); kind=b.getString("kind",""); selectedKind=b.getString("selectedKind","video");
            if(!id.isEmpty()){ status.setText("Test-ID: "+id); refreshCommand(); }
        }
        host.setOnFocusChangeListener((v,has)->{if(!has)refreshCommand();});
    }
    @Override protected void onSaveInstanceState(Bundle b){
        super.onSaveInstanceState(b); b.putString("id",id); b.putString("kind",kind); b.putString("selectedKind",selectedKind);
    }
    private TextView text(String s,int size,int color){
        TextView t=new TextView(this); t.setText(s); t.setTextSize(size); t.setTextColor(color); t.setPadding(0,dp(5),0,dp(5)); return t;
    }
    private TextView caption(String s){TextView t=text(s,14,MUTED);layout.addView(t);return t;}
    private void heading(String s,int size,int color){TextView t=text(s,size,color);t.setTypeface(Typeface.DEFAULT,Typeface.BOLD);layout.addView(t);}
    private void section(String s){TextView t=text(s,19,GREEN);t.setTypeface(Typeface.DEFAULT,Typeface.BOLD);t.setPadding(0,dp(22),0,dp(6));layout.addView(t);}
    private void panel(TextView t){GradientDrawable bg=new GradientDrawable(); bg.setColor(PANEL);bg.setCornerRadius(dp(12));t.setBackground(bg);t.setPadding(dp(14),dp(14),dp(14),dp(14));layout.addView(t);}
    private Button button(String s,Runnable action){Button b=new Button(this);b.setText(s);b.setAllCaps(false);b.setOnClickListener(v->action.run());layout.addView(b);return b;}
    private void smallButton(LinearLayout parent,String s,Runnable action){
        Button b=new Button(this);b.setText(s);b.setAllCaps(false);b.setOnClickListener(v->action.run());
        if(parent.getOrientation()==LinearLayout.HORIZONTAL)parent.addView(b,new LinearLayout.LayoutParams(0,-2,1));
        else parent.addView(b,new LinearLayout.LayoutParams(-1,-2));
    }
    private void pick(String k){
        if(busy)return;
        if(!permission.isChecked()){toast("Bekräfta att materialet får användas först.");return;}
        selectedKind=k;
        Intent i=new Intent(Intent.ACTION_OPEN_DOCUMENT);
        i.setType(k+"/*");i.addCategory(Intent.CATEGORY_OPENABLE);startActivityForResult(i,PICK);
    }
    @Override protected void onActivityResult(int request,int code,Intent data){
        super.onActivityResult(request,code,data);
        if(code!=RESULT_OK||data==null||data.getData()==null||busy)return;
        Uri uri=data.getData();
        if(request==PICK) export(uri,selectedKind);
        if(request==RESULT) readResult(uri);
    }
    private void export(Uri source,String type){
        busy=true; copy.setEnabled(false);status.setText("Kopierar lokalt till Hämtade filer …");
        String next=UUID.randomUUID().toString().replace("-","");
        new Thread(()->{
            Uri destination=null;
            try{
                ContentValues values=new ContentValues();
                values.put(MediaStore.MediaColumns.DISPLAY_NAME,next+".media");
                values.put(MediaStore.MediaColumns.MIME_TYPE,"application/octet-stream");
                values.put(MediaStore.MediaColumns.RELATIVE_PATH,DIR);
                values.put(MediaStore.MediaColumns.IS_PENDING,1);
                destination=getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI,values);
                if(destination==null)throw new IOException("Kunde inte skapa filen");
                try(InputStream in=getContentResolver().openInputStream(source);OutputStream out=getContentResolver().openOutputStream(destination)){
                    if(in==null||out==null)throw new IOException("Kunde inte öppna filen");
                    byte[] buf=new byte[65536];int n;long size=0;
                    while((n=in.read(buf))!=-1){size+=n;if(size>MAX)throw new IOException("Max 100 MiB");out.write(buf,0,n);}
                    if(size==0)throw new IOException("Tom fil");
                }
                values.clear(); values.put(MediaStore.MediaColumns.IS_PENDING,0);getContentResolver().update(destination,values,null,null);
                runOnUiThread(()->{id=next;kind=type;busy=false;status.setText("Vald "+kind+" · test "+id);refreshCommand();});
            }catch(Exception e){
                if(destination!=null)try{getContentResolver().delete(destination,null,null);}catch(Exception ignored){}
                runOnUiThread(()->{busy=false;status.setText("Importfel: "+e.getMessage());refreshCommand();});
            }
        }).start();
    }
    private String makeCommand(){
        String target=host.getText().toString().trim();
        if(!target.matches("[A-Za-z0-9_][A-Za-z0-9_.-]*@[A-Za-z0-9][A-Za-z0-9.-]*")||!id.matches("[a-f0-9]{32}")||!kind.matches("audio|video|image"))return "";
        prefs.edit().putString("host",target).apply();
        String root="/storage/emulated/0/"+DIR;
        return "(\nset -e\nset -o pipefail\nssh -T '"+target+"' 'cd \"$HOME/Analysapp/pi\" && .venv/bin/python -u test_lab.py --stdin --kind "+kind+" --id "+id+"' < '"+root+id+".media' | tee '"+root+id+".result.json'\necho 'TEST KLART'\n)";
    }
    private void refreshCommand(){
        String c=makeCommand();command.setText(c.isEmpty()?"Välj en fil och ange giltig SSH-adress.":c);copy.setEnabled(!c.isEmpty()&&!busy);
    }
    private void copyCommand(){
        refreshCommand();String c=makeCommand();if(c.isEmpty())return;
        ClipboardManager cb=(ClipboardManager)getSystemService(CLIPBOARD_SERVICE);
        cb.setPrimaryClip(ClipData.newPlainText("Test Lab-kommando",c));toast("Kopierat");
    }
    private void readResult(Uri uri){
        busy=true;
        new Thread(()->{
            try(InputStream in=getContentResolver().openInputStream(uri)){
                if(in==null)throw new IOException("Kunde inte öppna resultat");
                ByteArrayOutputStream bytes=new ByteArrayOutputStream();byte[] buf=new byte[8192];int n;
                while((n=in.read(buf))!=-1){if(bytes.size()+n>10*1024*1024)throw new IOException("Resultat för stort");bytes.write(buf,0,n);}
                JSONObject j=new JSONObject(bytes.toString(StandardCharsets.UTF_8.name()));
                String rid=j.getString("test_id");if(!rid.matches("[a-f0-9]{32}")||j.getInt("schema_version")!=1)throw new IOException("Fel resultatformat");
                JSONArray lines=j.getJSONArray("report");StringBuilder out=new StringBuilder("Test "+rid+"\n");
                for(String part:new String[]{"audio","visual"}){
                    JSONObject m=j.optJSONObject(part);
                    if(m!=null){out.append(part.equals("audio")?"Ljud: ":"Bild: ").append(m.optString("status")).append("\n");if(m.has("error"))out.append(m.optString("error")).append("\n");}
                }
                for(int l=0;l<lines.length();l++)out.append(lines.getString(l)).append("\n");
                runOnUiThread(()->{busy=false;resultId=rid;report.setText(out.toString());updateHistory();});
            }catch(Exception e){runOnUiThread(()->{busy=false;toast("Resultatfel: "+e.getMessage());});}
        }).start();
    }
    private void rate(String value){
        if(resultId.isEmpty()||busy){toast("Öppna ett färdigt resultat först.");return;}
        prefs.edit().putString("rating_"+resultId,value).apply();updateHistory();toast("Bedömningen sparad lokalt");
    }
    private void updateHistory(){
        int count=0;for(String k:prefs.getAll().keySet())if(k.startsWith("rating_"))count++;
        history.setText("Bedömda tester: "+count+(resultId.isEmpty()?"":"\nAktuell bedömning: "+prefs.getString("rating_"+resultId,"ej bedömt")));
    }
    private void toast(String msg){Toast.makeText(this,msg,Toast.LENGTH_LONG).show();}
}
